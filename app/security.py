"""Telegram WebApp initData verification + constant-time admin token check."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from fastapi import Header, HTTPException

from .config import settings


class InitDataError(ValueError):
    pass


def verify_init_data(init_data: str, bot_token: str, max_age: int = 86400) -> dict:
    """Validate Telegram.WebApp.initData (HMAC-SHA256, see core.telegram.org/bots/webapps)."""
    if not init_data or not bot_token:
        raise InitDataError("missing initData")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received = pairs.pop("hash", None)
    if not received:
        raise InitDataError("missing hash")
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        raise InitDataError("bad signature")
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError as e:
        raise InitDataError("bad auth_date") from e
    if max_age and time.time() - auth_date > max_age:
        raise InitDataError("initData expired")
    try:
        user = json.loads(pairs["user"])
    except (KeyError, json.JSONDecodeError) as e:
        raise InitDataError("missing user") from e
    return {"user": user, "auth_date": auth_date, "raw": pairs}


def tokens_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


async def require_admin(
    x_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    token = x_admin_token or ""
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:]
    # Always run the comparison so timing doesn't reveal whether a token is configured.
    expected = settings.admin_token or "\x00disabled\x00"
    ok = tokens_equal(token, expected) and bool(settings.admin_token)
    if not ok:
        raise HTTPException(status_code=401, detail="invalid admin token")
