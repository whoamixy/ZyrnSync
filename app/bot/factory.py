from __future__ import annotations

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode

from ..config import settings
from . import handlers

MENU_COMMANDS = [
    ("start", "🚀 Launch Zynex"),
    ("quality", "🎧 Audio Quality"),
    ("cancel", "⏹️ Cancel Downloads"),
    ("premium", "💎 Premium Plans"),
    ("privacy", "🔐 Privacy Info"),
    ("dmca", "©️ Copyright Support"),
]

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


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(handlers.router)
    return dp
