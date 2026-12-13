"""Job submission (limits/quota/priority) and cancellation."""
from __future__ import annotations

import uuid

from aiogram import Bot
from sqlalchemy import func, select

from ..bot.progress import ProgressReporter
from ..config import settings
from ..db import session_scope
from ..models import Job, User
from ..providers.base import Track
from ..redis_client import get_redis
from . import queue
from .users import consume_quota, is_premium, limits_for, refund_quota


async def submit(bot: Bot, user_id: int, chat_id: int, tracks: list[Track], title: str) -> tuple[bool, str]:
    """Validate against FRESH db state, reserve quota, create the job, enqueue it.
    Returns (ok, message_for_user)."""
    if not tracks:
        return False, "Nothing to download."
    notes: list[str] = []
    async with session_scope() as s:
        user = await s.get(User, user_id)  # fresh read, never trust cached handler state
        if user is None or user.is_banned:
            return False, "Your access has been restricted."
        lim = limits_for(user)
        active = (await s.execute(select(func.count(Job.id)).where(
            Job.user_id == user_id, Job.status.in_(("queued", "running"))))).scalar_one()
        if active >= settings.max_active_jobs_per_user:
            return False, "You already have active downloads. Wait for them or use /cancel."
        if len(tracks) > lim.batch:
            notes.append(f"Batch capped at {lim.batch} tracks on your plan.")
            tracks = tracks[:lim.batch]
        granted = await consume_quota(s, user_id, len(tracks))
        if granted == 0:
            hint = "" if is_premium(user) else "\nUpgrade with /premium for a much higher daily limit."
            return False, f"Daily limit reached ({lim.daily}/day).{hint}"
        if granted < len(tracks):
            notes.append(f"Only {granted} downloads left today — trimmed.")
            tracks = tracks[:granted]
        job = Job(id=uuid.uuid4().hex[:12], user_id=user_id, chat_id=chat_id, title=title[:250], total=len(tracks),
                  payload={"items": [{"track": t.to_dict(), "state": "pending", "detail": ""} for t in tracks]})
        s.add(job)
        priority = lim.priority
    rep = ProgressReporter(bot, chat_id, job.id)
    msg_id = await rep.start(title, len(tracks))
    async with session_scope() as s:
        j = await s.get(Job, job.id)
        j.progress_message_id = msg_id
    await queue.enqueue(job.id, priority)
    return True, " ".join(notes)


async def failed_tracks(job_id: str, user_id: int) -> tuple[str, list[Track]]:
    """Tracks of a finished job that failed (not blocked / oversized: retrying those cannot help)."""
    async with session_scope() as s:
        job = await s.get(Job, job_id)
        if not job or job.user_id != user_id or job.status in ("queued", "running"):
            return "", []
        items = (job.payload or {}).get("items", [])
        return job.title, [Track.from_dict(i["track"]) for i in items if i.get("state") == "failed"]


async def cancel_job(bot: Bot, job_id: str, user_id: int | None = None) -> bool:
    """Immediately stops remaining items. Running jobs notice within ~1s and abort the current item."""
    async with session_scope() as s:
        job = await s.get(Job, job_id)
        if not job or job.status not in ("queued", "running") or (user_id and job.user_id != user_id):
            return False
        await queue.request_cancel(job_id)
        orphaned = job.status == "running" and not await get_redis().exists(f"run:{job_id}")  # no live worker
        if (job.status == "queued" and await queue.remove_from_queue(job_id)) or orphaned:
            await queue.remove_from_queue(job_id)
            job.status = "cancelled"
            await refund_quota(s, job.user_id, job.total)
            rep = ProgressReporter(bot, job.chat_id, job.id, job.progress_message_id)
            rep._pinned = True
            await rep.finish("<b>Cancelled</b> before it started.")
    return True


async def cancel_user_jobs(bot: Bot, user_id: int) -> int:
    async with session_scope() as s:
        ids = (await s.execute(select(Job.id).where(
            Job.user_id == user_id, Job.status.in_(("queued", "running"))))).scalars().all()
    n = 0
    for jid in ids:
        n += await cancel_job(bot, jid, user_id)
    return n
