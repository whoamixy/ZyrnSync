"""Per-item delivery pipeline: cache -> source selection (+fallback) -> download -> ffmpeg -> upload."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter

from ..config import settings
from ..providers.base import ProviderError, Track
from ..providers.http import client
from ..providers.router import MultiSourceRouter
from ..services.cache import drop_cached, get_cached, store_cached
from ..bot import fmt
from ..services.licence import classify
from ..services.resilience import KeyedLock, retry_async
from ..services.quality import CONTAINER, DownloadOption, Plan, Preset, fallback_note, plan_for, rank_options
from . import ffmpeg
from .uploader import Uploader

log = logging.getLogger(__name__)
MAX_DOWNLOAD = max(settings.max_upload_bytes * 4, 300 * 1024 * 1024)
AUDIO_EXT = {"mp3", "m4a"}
_LOCKS = KeyedLock()  # identical in-flight work (same track + quality) is serialised, the 2nd caller hits the cache
_dl_slots: asyncio.Semaphore | None = None
_enc_slots: asyncio.Semaphore | None = None


def _slots() -> tuple[asyncio.Semaphore, asyncio.Semaphore]:
    global _dl_slots, _enc_slots
    if _dl_slots is None:
        _dl_slots = asyncio.Semaphore(max(1, settings.max_parallel_downloads))
        _enc_slots = asyncio.Semaphore(max(1, settings.max_parallel_encodes))
    return _dl_slots, _enc_slots  # type: ignore[return-value]


@dataclass
class ItemResult:
    status: str  # done | cached | link | failed | blocked | too_large
    title: str
    detail: str = ""  # actual delivered format
    note: str = ""  # fallback explanation
    link: str = ""


@dataclass
class JobContext:
    bot: Bot
    chat_id: int
    router: MultiSourceRouter
    uploader: Uploader
    preset: Preset
    delivery: str
    zip_mode: bool
    captions: bool
    spectrogram: bool
    workdir: Path
    caption_style: str = "default"
    caption_custom: str = ""
    prefs: dict = field(default_factory=dict)  # user's provider_prefs (enabled/priority) for fallback routing
    zip_files: list[tuple[Path, str]] = field(default_factory=list)
    zip_bytes: int = 0


def safe_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", s).strip(" .")[:100] or "track"


def caption_for(t: Track, detail: str, note: str, style: str = "default", custom: str = "") -> str | None:
    lic = classify(t.license)
    return fmt.caption(title=t.title, artist=t.artist, album=t.album, duration=t.duration, detail=detail, note=note,
                       licence=lic.label if lic.kind != "unknown" else "", source=t.provider.title(),
                       style=style, custom=custom)


def _cap(ctx: "JobContext", t: Track, detail: str, note: str) -> str | None:
    if not ctx.captions:
        return None
    return caption_for(t, detail, note, ctx.caption_style, ctx.caption_custom)


def _transient(e: BaseException) -> bool:
    return (isinstance(e, ProviderError) and e.transient) or isinstance(e, (httpx.TransportError, httpx.TimeoutException,
                                                                            asyncio.TimeoutError))


async def _stream_to(opt: DownloadOption, dest: Path) -> None:
    async with client().stream("GET", opt.url, headers=opt.headers) as r:
        if r.status_code != 200:
            raise ProviderError(f"source returned HTTP {r.status_code}", transient=r.status_code in (429, 500, 502, 503, 504))
        ctype = r.headers.get("content-type", "")
        if ctype.startswith("text/") or "html" in ctype or "json" in ctype:
            raise ProviderError("source returned a page instead of audio")
        if int(r.headers.get("content-length") or 0) > MAX_DOWNLOAD:
            raise ProviderError("source file is too large")
        total = 0
        with dest.open("wb") as f:
            async for chunk in r.aiter_bytes(262144):
                total += len(chunk)
                if total > MAX_DOWNLOAD:
                    raise ProviderError("source file is too large")
                f.write(chunk)


async def download(opt: DownloadOption, dest: Path) -> None:
    """Bounded concurrency, per-file stall timeout and one jittered retry for transient failures."""
    if opt.url.startswith("file://"):
        src = Path(unquote(urlparse(opt.url).path))
        await asyncio.get_running_loop().run_in_executor(None, shutil.copyfile, src, dest)
        return

    async def once() -> None:
        dest.unlink(missing_ok=True)
        await asyncio.wait_for(_stream_to(opt, dest), settings.download_timeout)

    slots, _ = _slots()
    async with slots:
        await retry_async(once, attempts=2, retryable=_transient, base=0.6, cap=4.0)


async def _try_cache(ctx: JobContext, t: Track, qkey: str) -> ItemResult | None:
    row = await get_cached(t.provider, t.id, qkey)
    if not row:
        return None
    try:
        cap = _cap(ctx, t, row.info, row.note)
        if row.kind == "audio":
            await ctx.bot.send_audio(ctx.chat_id, row.file_id, caption=cap, title=t.title, performer=t.artist)
        else:
            await ctx.bot.send_document(ctx.chat_id, row.file_id, caption=cap)
        if ctx.spectrogram and row.spec_file_id:
            await ctx.bot.send_photo(ctx.chat_id, row.spec_file_id)
        return ItemResult("cached", t.display, row.info, row.note)
    except TelegramBadRequest:
        await drop_cached(row.id)  # stale file_id -> rebuild
        return None
    except TelegramRetryAfter as e:
        await asyncio.sleep(min(e.retry_after, 30) + 0.5)
        return await _try_cache(ctx, t, qkey)


async def process_item(ctx: JobContext, t: Track) -> ItemResult:
    title = t.display
    ok, why = ctx.router.allowed(t)
    if not ok:
        return ItemResult("blocked", title, why)
    qkey = ctx.preset.key
    if ctx.delivery == "telegram" and not ctx.zip_mode:
        # Identical in-flight requests (same track + quality) are serialised: the second one finds the
        # cache entry the first one just stored and is answered instantly with the file_id.
        async with _LOCKS.hold((t.provider, t.id, qkey)):
            if hit := await _try_cache(ctx, t, qkey):
                return hit
            return await _produce(ctx, t, qkey)
    return await _produce(ctx, t, qkey)


async def _produce(ctx: JobContext, t: Track, qkey: str) -> ItemResult:
    """Primary source first; on a miss fail over to the closest licensed copy on another enabled source."""
    try:
        return await _attempt(ctx, t, t, qkey)
    except (ProviderError, ffmpeg.MediaError, httpx.HTTPError, OSError, asyncio.TimeoutError) as first:
        if not settings.fallback_providers:
            raise
        log.info("primary source failed for %s: %s", t.display, first)
        try:
            alts = await asyncio.wait_for(ctx.router.find_alternatives(t, ctx.prefs), settings.provider_timeout + 4)
        except Exception:  # noqa: BLE001 - fallback is best-effort
            alts = []
        last: BaseException = first
        for alt in alts:
            try:
                res = await _attempt(ctx, alt, t, qkey)
                src = ctx.router.get(alt.provider).display_name
                res.note = " ".join(x for x in (res.note, f"Fetched from {src} (closest match).") if x)
                return res
            except (ProviderError, ffmpeg.MediaError, httpx.HTTPError, OSError, asyncio.TimeoutError) as e:
                last = e
        raise last


async def _attempt(ctx: JobContext, src_t: Track, orig: Track, qkey: str) -> ItemResult:
    """One complete delivery attempt from `src_t`. The cache entry is keyed by the ORIGINAL track."""
    provider = ctx.router.get(src_t.provider)
    ok, why = ctx.router.allowed(src_t)
    if not ok:
        raise ProviderError(f"not deliverable ({why})")
    t, title = src_t, orig.display
    _, enc_slots = _slots()

    # ask the source what it really has, best match first
    options = rank_options(await ctx.router.call(provider, lambda: provider.download_options(t)), ctx.preset)
    if not options:
        raise ProviderError("no downloadable file")

    if ctx.delivery == "links":
        best = options[0]
        if best.url.startswith("file://"):
            return ItemResult("failed", title, "Library files can't be shared as links")
        kind = "lossless" if best.lossless else f"~{best.bitrate_kbps} kbps"
        return ItemResult("link", title, f"{best.codec.upper()} {kind} (estimated)", link=best.url)

    ctx.workdir.mkdir(parents=True, exist_ok=True)
    stem = safe_name(f"{t.artist} - {t.title}") if t.artist else safe_name(t.title)
    src = ctx.workdir / f"{hashlib.sha1(f'{t.provider}:{t.id}'.encode()).hexdigest()[:12]}.src"
    chosen, last = None, None
    for opt in options:  # graceful fallback through the ranked options
        try:
            await download(opt, src)
            chosen = opt
            break
        except (ProviderError, httpx.HTTPError, OSError, asyncio.TimeoutError) as e:
            last = e
            src.unlink(missing_ok=True)
    if chosen is None:
        raise last if isinstance(last, ProviderError) else ProviderError(f"download failed ({fmt.friendly_error(last)})")

    info = await ffmpeg.probe(src)
    plan = plan_for(info, ctx.preset)
    lic = classify(t.license)
    nd_note = ""
    if lic.no_derivatives and plan.action == "transcode" and info.codec in CONTAINER:
        ext, mime = CONTAINER[info.codec]  # ND licence: never re-encode, deliver the original audio
        plan, nd_note = Plan("copy", info.codec, ext, mime), "Delivered unmodified: the licence forbids derivatives."
    cover, thumb = await ffmpeg.prepare_cover(t.cover_url, ctx.workdir)
    out = ctx.workdir / f"{stem}.{plan.ext}"
    async with enc_slots:
        await ffmpeg.encode(src, out, plan, {"title": t.title, "artist": t.artist, "album": t.album,
                                             "comment": f"{lic.label} · {t.page_url}".strip(" ·")}, cover)
    src.unlink(missing_ok=True)
    delivered = info if plan.action == "copy" else await ffmpeg.probe(out)  # report what we REALLY made
    detail = delivered.describe()
    note = " ".join(x for x in (fallback_note(ctx.preset, delivered, provider.display_name), nd_note) if x)

    size = out.stat().st_size
    if size > settings.max_upload_bytes or (ctx.zip_mode and ctx.zip_bytes + size > settings.max_upload_bytes):
        out.unlink(missing_ok=True)
        link = "" if chosen.url.startswith("file://") else chosen.url
        return ItemResult("too_large", title, f"{detail} · {fmt.fmt_size(size)}", link=link)

    spec_path = None
    if ctx.spectrogram:
        sp = ctx.workdir / f"{stem}.png"
        spec_path = sp if await ffmpeg.spectrogram(out, sp) else None

    if ctx.zip_mode:  # files are bundled by the job runner
        ctx.zip_bytes += size
        ctx.zip_files.append((out, out.name))
        if spec_path:
            ctx.zip_files.append((spec_path, spec_path.name))
        return ItemResult("done", title, detail, note)

    sent = await ctx.uploader.send_track(
        ctx.bot, ctx.chat_id, out, as_audio=plan.ext in AUDIO_EXT, caption=_cap(ctx, t, detail, note),
        title=t.title, performer=t.artist, duration=int(delivered.duration), thumb=thumb)
    spec_id = await ctx.uploader.send_photo(ctx.bot, ctx.chat_id, spec_path) if spec_path else None
    arch = await ctx.uploader.archive(ctx.bot, ctx.chat_id, sent.message_id)
    await store_cached(orig.provider, orig.id, qkey, file_id=sent.file_id,
                       kind="audio" if plan.ext in AUDIO_EXT else "document", ext=plan.ext, mime=plan.mime,
                       info=detail, note=note, size=size, spec_file_id=spec_id, archive_message_id=arch)
    out.unlink(missing_ok=True)
    return ItemResult("done", title, detail, note)
