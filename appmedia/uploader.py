"""Telegram upload layer.

Default: Bot API (works with the cloud API or a self-hosted Local Bot API server — set
LOCAL_BOT_API_URL and MAX_UPLOAD_MB=1999 for files up to 2 GB).

MTProto hook: set UPLOADER_CLASS=package.module.MyUploader. Subclass `Uploader` and override
`send_track` / `send_document` to push the file any way you like (e.g. Pyrogram/Telethon into an
archive channel, then `bot.copy_message` to the user). Return a SentFile with a *Bot API* file_id.
"""
from __future__ import annotations

import asyncio
import importlib
from dataclasses import dataclass
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import FSInputFile

from ..config import settings


@dataclass
class SentFile:
    file_id: str
    message_id: int
    size: int = 0


async def flood_safe(factory, attempts: int = 3):
    """Telegram answers 429 with retry_after; wait exactly that long instead of failing the track."""
    for i in range(attempts):
        try:
            return await factory()
        except TelegramRetryAfter as e:
            if i + 1 >= attempts:
                raise
            await asyncio.sleep(min(e.retry_after, 30) + 0.5)


class Uploader:
    async def send_track(self, bot: Bot, chat_id: int, path: Path, *, as_audio: bool, caption: str | None,
                         title: str, performer: str, duration: int, thumb: Path | None) -> SentFile:
        if as_audio:  # Telegram's audio player only supports MP3/M4A
            m = await flood_safe(lambda: bot.send_audio(
                chat_id, FSInputFile(path), caption=caption, title=title, performer=performer,
                duration=duration or None, thumbnail=FSInputFile(thumb) if thumb else None))
            return SentFile(m.audio.file_id, m.message_id, m.audio.file_size or 0)
        m = await flood_safe(lambda: bot.send_document(
            chat_id, FSInputFile(path), caption=caption, thumbnail=FSInputFile(thumb) if thumb else None))
        return SentFile(m.document.file_id, m.message_id, m.document.file_size or 0)

    async def send_document(self, bot: Bot, chat_id: int, path: Path, caption: str | None) -> SentFile:
        m = await flood_safe(lambda: bot.send_document(chat_id, FSInputFile(path), caption=caption))
        return SentFile(m.document.file_id, m.message_id, m.document.file_size or 0)

    async def send_photo(self, bot: Bot, chat_id: int, path: Path, caption: str | None = None) -> str:
        m = await flood_safe(lambda: bot.send_photo(chat_id, FSInputFile(path), caption=caption))
        return m.photo[-1].file_id

    async def archive(self, bot: Bot, chat_id: int, message_id: int) -> int | None:
        if not settings.archive_channel_id:
            return None
        try:
            r = await bot.copy_message(settings.archive_channel_id, chat_id, message_id, disable_notification=True)
            return r.message_id
        except Exception:  # noqa: BLE001 - archive is best-effort
            return None


def load_uploader() -> Uploader:
    if not settings.uploader_class:
        return Uploader()
    mod, _, cls = settings.uploader_class.rpartition(".")
    return getattr(importlib.import_module(mod), cls)()
