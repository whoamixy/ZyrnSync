"""Single, updatable, pinned progress message with a live counter and a Cancel button."""
from __future__ import annotations

import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from . import fmt


def cancel_kb(job_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⏹️ Cancel", callback_data=f"c:{job_id}")]])


def bar(done: int, total: int, width: int = 10) -> str:
    n = round(width * done / total) if total else 0
    return "▰" * n + "▱" * (width - n)


class ProgressReporter:
    MIN_INTERVAL = 1.3  # stay far from Telegram's edit flood limits

    def __init__(self, bot: Bot, chat_id: int, job_id: str, message_id: int | None = None):
        self.bot, self.chat_id, self.job_id, self.message_id = bot, chat_id, job_id, message_id
        self._last = 0.0
        self._pinned = False

    async def start(self, title: str, total: int) -> int | None:
        text = (f"{fmt.ic('wait')} <b>Queued</b> · {total} track{'s' if total != 1 else ''}\n"
                f"{fmt.esc(fmt.clip(title, 60))}")
        try:
            m = await self.bot.send_message(self.chat_id, text, reply_markup=cancel_kb(self.job_id))
            self.message_id = m.message_id
            try:
                await self.bot.pin_chat_message(self.chat_id, m.message_id, disable_notification=True)
                self._pinned = True
            except TelegramAPIError:
                pass  # groups without pin rights etc.
        except TelegramAPIError:
            return None
        return self.message_id

    async def _edit(self, text: str, kb: InlineKeyboardMarkup | None) -> None:
        if not self.message_id:
            return
        try:
            await self.bot.edit_message_text(text, chat_id=self.chat_id, message_id=self.message_id, reply_markup=kb)
        except TelegramBadRequest:
            pass  # "message is not modified" / deleted
        except TelegramRetryAfter:
            pass  # skip this tick, the next update will carry the newest state

    async def update(self, current: int, total: int, title: str, force: bool = False, note: str = "") -> None:
        now = time.monotonic()
        if not force and now - self._last < self.MIN_INTERVAL:
            return
        self._last = now
        pct = round(100 * (current - 1) / total) if total else 0
        text = (f"{fmt.ic('dl')} <b>{current}/{total}</b>  {bar(current - 1, total)} {pct}%\n"
                f"{fmt.esc(fmt.clip(title, 60))}" + (f"\n<i>{fmt.esc(fmt.clip(note, 70))}</i>" if note else ""))
        await self._edit(text, cancel_kb(self.job_id))

    async def finish(self, text: str, kb: InlineKeyboardMarkup | None = None) -> None:
        await self._edit(text, kb)
        if self._pinned and self.message_id:
            try:
                await self.bot.unpin_chat_message(self.chat_id, self.message_id)
            except TelegramAPIError:
                pass
