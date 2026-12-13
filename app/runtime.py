"""Process lifecycle: DB init, bot, worker pool, polling/webhook, broadcast resume."""
from __future__ import annotations

import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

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

COMMANDS = [
    BotCommand(command="start", description="Launch Bot & Welcome"),
    BotCommand(command="s", description="Search music"),
    BotCommand(command="help", description="How to use the bot"),
    BotCommand(command="settings", description="Manage settings"),
    BotCommand(command="quality", description="Choose audio quality"),
    BotCommand(command="cancel", description="Cancel active downloads"),
    BotCommand(command="premium", description="Premium access & features"),
    BotCommand(command="donate", description="Support the bot"),
    BotCommand(command="privacy", description="Privacy policy"),
    BotCommand(command="dmca", description="DMCA & copyright info"),
]


class Runtime:
    bot: Bot
    dp: Dispatcher
    uploader: Uploader

    def __init__(self) -> None:
        self.tasks: list[asyncio.Task] = []

    async def start(self, role: str) -> None:
        self._validate(role)
        await init_db()
        await self._wait_redis()
        self.bot, self.dp, self.uploader = build_bot(), build_dispatcher(), load_uploader()
        if settings.bot_token and role in ("all", "web"):
            me = await self.bot.get_me()  # fails the deploy on an invalid token instead of a silent dead bot
            log.info("bot authorised as @%s", me.username)
            try:
                await self.bot.set_my_commands(COMMANDS)
            except Exception:  # noqa: BLE001
                log.exception("set_my_commands failed (non-fatal)")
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
                self.tasks.append(asyncio.create_task(self._poll()))
        elif not settings.bot_token:
            log.warning("BOT_TOKEN is not set: the bot is disabled, only the web API/admin is running")
        log.info("runtime started (role=%s)", role)

    @staticmethod
    def _validate(role: str) -> None:
        problems = []
        if settings.bot_token and ":" not in settings.bot_token:
            problems.append("BOT_TOKEN is malformed (expected '<id>:<secret>' from @BotFather)")
        if settings.use_webhook and role in ("all", "web"):
            if not settings.public_base_url.startswith("https://"):
                problems.append("USE_WEBHOOK=true needs PUBLIC_BASE_URL to be a public https:// URL "
                                f"(got {settings.public_base_url!r})")
            if settings.webhook_secret == "change-me-webhook":
                problems.append("USE_WEBHOOK=true needs WEBHOOK_SECRET set to a random string")
        on_railway = bool(os.environ.get("RAILWAY_ENVIRONMENT"))
        if on_railway and role in ("all", "web") and not settings.bot_token:
            problems.append("BOT_TOKEN is required on Railway (get one from @BotFather)")
        if on_railway and settings.database_url.startswith("sqlite"):
            problems.append("DATABASE_URL is unset (SQLite is ephemeral on Railway); attach Postgres")
        if settings.redis_url.startswith("redis://localhost"):
            log.warning("REDIS_URL is the localhost default; on Railway set it to the Redis service URL")
        if problems:
            for p in problems:
                log.error("CONFIG ERROR: %s", p)
            raise RuntimeError("invalid configuration: " + "; ".join(problems))

    @staticmethod
    async def _wait_redis(attempts: int = 10) -> None:
        """Retry briefly (Redis may boot after the app); then fail loudly instead of hanging."""
        for i in range(1, attempts + 1):
            try:
                await asyncio.wait_for(get_redis().ping(), timeout=5)
                return
            except Exception as e:  # noqa: BLE001
                log.error("Redis not reachable (%s: %s) [attempt %d/%d]; check REDIS_URL",
                          type(e).__name__, e, i, attempts)
                if i == attempts:
                    raise RuntimeError("Redis unreachable: set REDIS_URL to a reachable Redis instance") from e
                await asyncio.sleep(min(2 * i, 10))

    async def _poll(self) -> None:
        while True:
            try:
                await self.dp.start_polling(self.bot, allowed_updates=ALLOWED_UPDATES, handle_signals=False)
                return
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("polling crashed (409 Conflict if another instance polls); retrying in 10s")
                await asyncio.sleep(10)

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        bot = getattr(self, "bot", None)
        if bot is not None:
            await bot.session.close()
        await close_http()


runtime = Runtime()
