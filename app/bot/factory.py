from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.types import ErrorEvent

from ..config import settings
from . import handlers

MENU_COMMANDS = [
    ("start", "🚀 Launch Zynex"),
    ("help", "❓ How to Use"),
    ("settings", "⚙️ Settings"),
    ("quality", "🎧 Audio Quality"),
    ("cancel", "⏹️ Cancel Downloads"),
    ("premium", "💎 Premium Plans"),
    ("privacy", "🔐 Privacy Info"),
    ("dmca", "©️ Copyright Support"),
]

log = logging.getLogger(__name__)

ALLOWED_UPDATES = ["message", "callback_query", "pre_checkout_query"]


def build_bot() -> Bot:
    """Cloud Bot API by default; a self-hosted Local Bot API server when LOCAL_BOT_API_URL is set
    (lifts the 50 MB upload / 20 MB download limits)."""
    if settings.local_bot_api_url:
        session = AiohttpSession(api=TelegramAPIServer.from_base(settings.local_bot_api_url, is_local=True),
                                 timeout=900)
    else:
        session = AiohttpSession(timeout=300)
    return Bot(settings.bot_token or "0:missing-token", session=session,
               default=DefaultBotProperties(parse_mode=ParseMode.HTML))


async def on_error(event: ErrorEvent) -> bool:
    """Last resort: log the traceback and tell the user, so no command ever fails silently."""
    log.error("update handling failed", exc_info=event.exception)
    upd = event.update
    try:
        if upd.callback_query:
            await upd.callback_query.answer("⚠️ Something went wrong. Please try again.", show_alert=True)
        elif upd.message:
            await upd.message.answer(handlers.FALLBACK_ERR)
    except Exception:  # noqa: BLE001
        pass
    return True


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(handlers.router)
    dp.errors.register(on_error)
    return dp
