"""Process lifecycle: DB init, bot, worker pool, polling/webhook, broadcast resume."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher

from .bot.factory import ALLOWED_UPDATES, build_bot, build_dispatcher
from .config import settings
from .db import init_db
from .media.uploader import Uploader, load_uploader
from .providers.http import aclose as close_http
from .providers.router import router as sources
from .redis_client import get_redis
from .worker.broadcast import resume_broadcasts
from .worker.worker import recovery_loop, worker_loop

log = logging.getLogger("runtime")


class Runtime:
    bot: Bot
    dp: Dispatcher
    uploader: Uploader

    def __init__(self) -> None:
        self.tasks: list[asyncio.Task] = []

    async def start(self, role: str) -> None:
        await init_db()
        await get_redis().ping()
        self.bot, self.dp, self.uploader = build_bot(), build_dispatcher(), load_uploader()
        if role in ("all", "worker"):
            for i in range(settings.worker_concurrency):
                self.tasks.append(asyncio.create_task(worker_loop(i, self.bot, self.uploader, sources)))
            self.tasks.append(asyncio.create_task(recovery_loop()))
        if role in ("all", "web"):
            await resume_broadcasts(self.bot)
        if role in ("all", "web") and settings.bot_token:
            if settings.use_webhook:
                await self.bot.set_webhook(f"{settings.public_base_url.rstrip('/')}/telegram/webhook",
                                           secret_token=settings.webhook_secret, allowed_updates=ALLOWED_UPDATES,
                                           drop_pending_updates=False)
            elif role == "all":
                await self.bot.delete_webhook(drop_pending_updates=False)
                self.tasks.append(asyncio.create_task(
                    self.dp.start_polling(self.bot, allowed_updates=ALLOWED_UPDATES, handle_signals=False)))
        elif not settings.bot_token:
            log.warning("BOT_TOKEN is not set: the bot is disabled, only the web API/admin is running")
        log.info("runtime started (role=%s)", role)

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.bot.session.close()
        await close_http()


runtime = Runtime()
