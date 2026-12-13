"""Rate-limited, resumable broadcast worker."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import select

from ..config import settings
from ..db import session_scope
from ..models import Broadcast, User, utcnow

log = logging.getLogger(__name__)
_running: set[int] = set()
_tasks: set[asyncio.Task] = set()  # strong refs so tasks aren't garbage-collected


async def run_broadcast(bot: Bot, bid: int) -> None:
    if bid in _running:
        return
    _running.add(bid)
    delay = 1.0 / max(settings.broadcast_rps, 1.0)  # Telegram allows ~30 msg/s overall
    try:
        while True:
            async with session_scope() as s:
                b = await s.get(Broadcast, bid)
                if not b or b.status != "running":
                    return
                q = select(User.id).where(User.id > b.last_user_id, User.is_banned.is_(False)).order_by(User.id).limit(100)
                if b.premium_only:
                    q = q.where(User.premium_until > utcnow())
                ids = (await s.execute(q)).scalars().all()
                text = b.text
            if not ids:
                async with session_scope() as s:
                    (await s.get(Broadcast, bid)).status = "done"
                return
            sent = failed = 0
            for uid in ids:
                try:
                    await bot.send_message(uid, text, disable_web_page_preview=True)
                    sent += 1
                except TelegramRetryAfter as e:
                    await asyncio.sleep(e.retry_after + 1)
                    try:
                        await bot.send_message(uid, text, disable_web_page_preview=True)
                        sent += 1
                    except TelegramAPIError:
                        failed += 1
                except (TelegramForbiddenError, TelegramAPIError):
                    failed += 1
                await asyncio.sleep(delay)
            async with session_scope() as s:  # checkpoint -> resumable after restart
                b = await s.get(Broadcast, bid)
                b.last_user_id, b.sent, b.failed = ids[-1], b.sent + sent, b.failed + failed
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        log.exception("broadcast %s failed", bid)
        async with session_scope() as s:
            b = await s.get(Broadcast, bid)
            if b:
                b.status = "failed"
    finally:
        _running.discard(bid)


async def resume_broadcasts(bot: Bot) -> None:
    async with session_scope() as s:
        ids = (await s.execute(select(Broadcast.id).where(Broadcast.status == "running"))).scalars().all()
    for bid in ids:
        _tasks.add(t := asyncio.create_task(run_broadcast(bot, bid)))
        t.add_done_callback(_tasks.discard)
