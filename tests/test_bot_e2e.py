"""End-to-end through the real aiogram Dispatcher + middleware + SQLite + fakeredis, with a recording fake Telegram.
Needs real deps (aiogram, sqlalchemy, fakeredis); skipped otherwise."""
import asyncio
import time

import pytest

pytest.importorskip("aiogram")
pytest.importorskip("sqlalchemy")
fakeredis = pytest.importorskip("fakeredis")

from aiogram import Bot  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.methods import TelegramMethod  # noqa: E402
from aiogram.types import Update  # noqa: E402


_loop = asyncio.new_event_loop()
_run = _loop.run_until_complete


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self._mid = 100

    async def close(self): ...
    async def stream_content(self, *a, **k): yield b""

    async def make_request(self, bot, method: TelegramMethod, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if name in ("SendMessage", "EditMessageText"):
            self._mid += 1
            from pydantic import TypeAdapter
            data = {"message_id": self._mid, "date": int(time.time()), "chat": {"id": 1, "type": "private"},
                    "text": "x"}
            return TypeAdapter(method.__returning__).validate_python(data, context={"bot": bot})
        return True


def _upd(i, **kw):
    base = {"update_id": i}
    base.update(kw)
    return Update.model_validate(base)


def _msg(text, i):
    return _upd(i, message={"message_id": i, "date": int(time.time()),
                            "chat": {"id": 1, "type": "private"},
                            "from": {"id": 1, "is_bot": False, "first_name": "T", "username": "t"}, "text": text,
                            "entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
                            if text.startswith("/") else []})


def _cb(data, i):
    return _upd(i, callback_query={"id": str(i), "chat_instance": "c", "data": data,
                                   "from": {"id": 1, "is_bot": False, "first_name": "T"},
                                   "message": {"message_id": 5, "date": int(time.time()),
                                               "chat": {"id": 1, "type": "private"}, "text": "x"}})


@pytest.fixture()
def env(monkeypatch, tmp_path):
    import app.redis_client as rc
    from app.bot import handlers
    from app.bot.factory import build_dispatcher
    from app.db import init_db

    handlers.router._parent_router = None  # the module-level router is re-attached for every test
    fr = fakeredis.FakeAsyncRedis(decode_responses=True)
    monkeypatch.setattr(rc, "_redis", fr)
    monkeypatch.setattr(handlers.queue, "rate_limit", lambda uid, ms=700: asyncio.sleep(0, True))
    _run(init_db())

    async def _reset():  # the SQLite file persists between tests/runs: start from a clean user table
        from sqlalchemy import delete

        from app.db import session_scope
        from app.models import User
        async with session_scope() as s_:
            await s_.execute(delete(User))
    _run(_reset())
    session = FakeSession()
    return build_dispatcher(), Bot("1:x", session=session), session


COMMANDS = ["/start", "/help", "/settings", "/quality", "/cancel", "/premium", "/privacy", "/dmca", "/nope"]


@pytest.mark.parametrize("cmd", COMMANDS)
def test_every_command_replies(env, cmd):
    dp, bot, s = env
    _run(dp.feed_update(bot, _msg(cmd, 1)))
    sent = [c for c in s.calls if type(c).__name__ == "SendMessage"]
    assert sent, f"{cmd} produced no reply"
    assert sent[0].reply_markup is not None, f"{cmd} has no inline buttons"


@pytest.mark.parametrize("data", ["hm", "hp", "stg", "qm", "pm", "pv", "dm", "cl", "st:zip", "st:view", "st:delivery",
                                  "st:card", "st:caps", "st:spec", "q:low", "q:hifi", "x"])
def test_buttons_are_answered(env, data):
    dp, bot, s = env
    _run(dp.feed_update(bot, _msg("/start", 1)))
    s.calls.clear()
    _run(dp.feed_update(bot, _cb(data, 2)))
    assert any(type(c).__name__ == "AnswerCallbackQuery" for c in s.calls), f"{data} not answered"


def test_search_pagination_ui(env, monkeypatch):
    from app.bot import handlers
    from app.providers.base import Track

    dp, bot, s = env
    tracks = [Track("jamendo", str(i), f"Song {i}", "Artist", duration=100) for i in range(16)]

    async def fake_search(*a, **k):
        return tracks
    monkeypatch.setattr(handlers.sources, "search", fake_search)
    _run(dp.feed_update(bot, _msg("hello", 1)))
    sent = [c for c in s.calls if type(c).__name__ == "SendMessage" and c.reply_markup][-1]
    assert "hello" in sent.text
    rows = sent.reply_markup.inline_keyboard
    assert rows[0][0].text.startswith("🎵")
    nav = [r for r in rows if any(b.text == "1 / 2" for b in r)][0]
    assert [b.text for b in nav] == ["·", "1 / 2", "▶️"]
    key = nav[2].callback_data.split(":")[1]
    s.calls.clear()
    _run(dp.feed_update(bot, _cb(f"p:{key}:1", 2)))
    edit = [c for c in s.calls if type(c).__name__ == "EditMessageText"][0]
    assert "2 / 2" in edit.text
