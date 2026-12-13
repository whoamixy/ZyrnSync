"""Redis-backed worker pool. Durable job state is in the DB, so restarts resume unfinished work."""
from __future__ import annotations

import asyncio
import copy
import html
import logging
import shutil
from datetime import timedelta
from pathlib import Path

import httpx
from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError
from sqlalchemy import select

from ..bot import fmt
from ..bot.keyboards import retry_kb
from ..bot.progress import ProgressReporter
from ..config import settings
from ..db import session_scope
from ..media import ffmpeg
from ..media.pipeline import ItemResult, JobContext, process_item, safe_name
from ..media.uploader import Uploader
from ..models import Job, User, utcnow
from ..providers.base import ProviderError, Track
from ..providers.router import MultiSourceRouter
from ..redis_client import get_redis
from ..services import queue
from ..services.users import effective_quality, is_premium, refund_quota
from ..services.quality import PRESETS

log = logging.getLogger(__name__)
OK_STATES = {"done", "cached", "link"}


async def _safe(ctx: JobContext, t: Track) -> ItemResult:
    try:
        return await process_item(ctx, t)
    except TelegramForbiddenError:
        raise
    except asyncio.CancelledError:
        raise
    except (ProviderError, ffmpeg.MediaError, httpx.HTTPError, asyncio.TimeoutError, OSError) as e:
        return ItemResult("failed", t.display, fmt.friendly_error(e))
    except Exception:  # noqa: BLE001
        log.exception("item failed: %s", t.display)
        return ItemResult("failed", t.display, "unexpected error; tap Retry")


async def _save(job_id: str, items: list[dict], status: str | None = None) -> None:
    async with session_scope() as s:
        job = await s.get(Job, job_id)
        job.payload = {"items": copy.deepcopy(items)}
        job.done = sum(1 for i in items if i["state"] in OK_STATES)
        job.failed = sum(1 for i in items if i["state"] not in OK_STATES | {"pending"})
        if status:
            job.status = status


async def run_job(bot: Bot, uploader: Uploader, router: MultiSourceRouter, job_id: str) -> None:
    r = get_redis()
    await r.set(f"run:{job_id}", "1", ex=30)
    async with session_scope() as s:
        job = await s.get(Job, job_id)
        if not job or job.status not in ("queued", "running"):
            return
        user = await s.get(User, job.user_id)  # fresh settings at start of work
        job.status = "running"
        chat_id, title, msg_id = job.chat_id, job.title, job.progress_message_id
        items = copy.deepcopy(job.payload["items"])
        uid = job.user_id
        preset = PRESETS[effective_quality(user)]
        delivery, captions, spec = user.delivery, user.captions, user.spectrogram
        cstyle, ccustom, prefs = user.caption_style, user.caption_custom, dict(user.provider_prefs or {})
        zip_mode = user.zip_bundle and len(items) > 1 and user.delivery == "telegram"

    rep = ProgressReporter(bot, chat_id, job_id, msg_id)
    rep._pinned = True
    workdir = Path(settings.tmp_dir) / job_id
    ctx = JobContext(bot, chat_id, router, uploader, preset, delivery, zip_mode, captions, spec, workdir,
                     caption_style=cstyle, caption_custom=ccustom, prefs=prefs)
    total, cancelled, blocked_by_user = len(items), False, False

    try:
        for idx, it in enumerate(items):
            if it["state"] != "pending":
                continue  # resumed job: already handled before the restart
            if await queue.is_cancelled(job_id):
                cancelled = True
                break
            t = Track.from_dict(it["track"])
            await rep.update(idx + 1, total, t.display, force=True)
            task = asyncio.create_task(_safe(ctx, t))
            while True:
                finished, _ = await asyncio.wait({task}, timeout=1.0)
                await r.set(f"run:{job_id}", "1", ex=30)  # heartbeat
                if finished:
                    break
                if await queue.is_cancelled(job_id):
                    task.cancel()
                    cancelled = True
                    break
            if cancelled:
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
                break
            try:
                res = task.result()
            except TelegramForbiddenError:
                blocked_by_user = True
                break
            it.update(state=res.status, detail=res.detail, note=res.note, link=res.link)
            await _save(job_id, items)

        if not (cancelled or blocked_by_user):
            await _post_process(ctx, items, title, rep)
    finally:
        done = sum(1 for i in items if i["state"] in OK_STATES)
        status = "cancelled" if cancelled or blocked_by_user else ("done" if done else "failed")
        await _save(job_id, items, status)
        async with session_scope() as s:
            await refund_quota(s, uid, total - done)  # never charge for undelivered tracks
        shutil.rmtree(workdir, ignore_errors=True)
        await r.delete(f"run:{job_id}")

    retry_n = sum(1 for i in items if i["state"] == "failed")
    await rep.finish(_summary(items, cancelled), retry_kb(job_id, retry_n) if retry_n and not cancelled else None)
    if not cancelled and not blocked_by_user:
        await _sponsor(bot, chat_id, uid)


async def _post_process(ctx: JobContext, items: list[dict], title: str, rep: ProgressReporter) -> None:
    if ctx.delivery == "links":
        lines = [f"{k}. {html.escape(fmt.track_label(i['track']['artist'], i['track']['title'], 40))}\n"
                 f"   <a href=\"{html.escape(i['link'], quote=True)}\">{html.escape(i['detail'])}</a>"
                 for k, i in enumerate((x for x in items if x["state"] == "link"), 1)]
        for k in range(0, len(lines), 12):
            await ctx.bot.send_message(ctx.chat_id, "<b>Direct links</b> (from the sources; may expire)\n\n"
                                       + "\n".join(lines[k:k + 12]), disable_web_page_preview=True)
    # oversized files: offer the source link instead of silently dropping them
    big = [i for i in items if i["state"] == "too_large" and i.get("link")]
    if big:
        txt = "\n".join(f"<a href=\"{html.escape(i['link'], quote=True)}\">{html.escape(fmt.clip(i['track']['title'], 40))}</a> "
                        f"({html.escape(i['detail'])})" for i in big)
        await ctx.bot.send_message(ctx.chat_id, "Too large for a Telegram upload. Direct links:\n" + txt,
                                   disable_web_page_preview=True)
    if ctx.zip_mode and ctx.zip_files:
        manifest = ctx.workdir / "manifest.txt"
        manifest.write_text("\n".join(f"{i['track']['artist']} - {i['track']['title']} :: {i['detail']}"
                                      + (f" ({i['note']})" if i.get("note") else "")
                                      for i in items if i["state"] == "done"), "utf-8")
        z = ctx.workdir / f"{safe_name(title)}.zip"
        await ffmpeg.make_zip(ctx.zip_files + [(manifest, "manifest.txt")], z)
        delivered = False
        if z.stat().st_size > settings.max_upload_bytes:
            await ctx.bot.send_message(ctx.chat_id, f"{fmt.ic('warn')} The ZIP exceeds the upload limit. Try a lower "
                                                    "quality or turn ZIP off to receive tracks individually.")
            why = "ZIP too large for Telegram"
        else:
            try:
                await ctx.uploader.send_document(ctx.bot, ctx.chat_id, z, fmt.esc(fmt.clip(title, 200)))
                delivered = True
            except Exception as e:  # noqa: BLE001
                log.warning("zip upload failed: %s", e)
                why = "ZIP upload failed; tap Retry"
        if not delivered:  # never report files as delivered when the archive they live in was not sent
            for i in items:
                if i["state"] == "done":
                    i.update(state="failed", detail=why, note="")


def _summary(items: list[dict], cancelled: bool) -> str:
    ok = [i for i in items if i["state"] in OK_STATES]
    bad = [i for i in items if i["state"] not in OK_STATES | {"pending"}]
    head = f"{fmt.ic('cancel')} <b>Cancelled</b>" if cancelled else (
        f"{fmt.ic('ok')} <b>Done</b>" if ok else f"{fmt.ic('warn')} <b>Nothing delivered</b>")
    lines = [f"{head} · {len(ok)}/{len(items)} delivered"]
    notes = list(dict.fromkeys(i["note"] for i in items if i.get("note")))[:3]
    lines += [f"<i>{html.escape(fmt.clip(n, 140))}</i>" for n in notes]
    if bad:
        lines.append(f"{len(bad)} skipped:")
        lines += [f"· {html.escape(fmt.clip(i['track']['title'], 32))}: {html.escape(fmt.clip(i['detail'] or i['state'], 50))}"
                  for i in bad[:5]]
        if len(bad) > 5:
            lines.append(f"· and {len(bad) - 5} more")
    return fmt.fit_lines(lines, 3800)


async def _sponsor(bot: Bot, chat_id: int, uid: int) -> None:
    if not settings.sponsor_text:
        return
    async with session_scope() as s:
        u = await s.get(User, uid)  # fresh: premium may have been granted mid-job
        if u and not is_premium(u):
            await bot.send_message(chat_id, f"{html.escape(settings.sponsor_text)}\n<i>Premium removes this line.</i>",
                                   disable_web_page_preview=True)


async def worker_loop(n: int, bot: Bot, uploader: Uploader, router: MultiSourceRouter) -> None:
    log.info("worker %d started", n)
    while True:
        try:
            job_id = await queue.pop_job(timeout=5)
            if job_id:
                await run_job(bot, uploader, router, job_id)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("worker %d crashed on a job; continuing", n)
            await asyncio.sleep(1)


async def recovery_loop() -> None:
    """Re-enqueue jobs orphaned by a crash/restart (no queue entry, no live heartbeat)."""
    r = get_redis()
    while True:
        try:
            cutoff = utcnow() - timedelta(seconds=60)
            async with session_scope() as s:
                rows = (await s.execute(select(Job.id, Job.user_id).where(
                    Job.status.in_(("queued", "running")), Job.updated_at < cutoff))).all()
                users = {u.id: u for u in (await s.execute(select(User).where(User.id.in_([x[1] for x in rows])))).scalars()} if rows else {}
            in_q = await queue.queued_ids()
            for jid, uid in rows:
                if jid not in in_q and not await r.exists(f"run:{jid}"):
                    log.warning("recovering orphaned job %s", jid)
                    await queue.enqueue(jid, 0 if is_premium(users[uid]) else 1)
                    async with session_scope() as s:
                        j = await s.get(Job, jid)
                        j.updated_at = utcnow()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("recovery loop error")
        await asyncio.sleep(30)
