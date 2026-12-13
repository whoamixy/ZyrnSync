"""User state: plan, quota (re-checked against fresh DB state), settings, premium grants."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import User, utcnow
from .quality import PRESETS, is_locked


def is_premium(u: User) -> bool:
    return bool(u.premium_until and u.premium_until > utcnow())


@dataclass
class Limits:
    daily: int
    batch: int
    priority: int  # lower = served first


def limits_for(u: User) -> Limits:
    if is_premium(u):
        return Limits(settings.premium_daily_limit, settings.premium_batch_cap, 0)
    return Limits(settings.free_daily_limit, settings.free_batch_cap, 1)


def used_today(u: User) -> int:
    return u.usage_count if u.usage_date == utcnow().date() else 0


async def upsert_user(session: AsyncSession, tg_id: int, username: str | None, first_name: str) -> User:
    u = await session.get(User, tg_id)
    if u is None:
        u = User(id=tg_id, username=username, first_name=first_name or "")
        session.add(u)
    else:
        u.username, u.first_name, u.last_seen = username, first_name or u.first_name, utcnow()
    await session.flush()
    return u


async def consume_quota(session: AsyncSession, user_id: int, n: int) -> int:
    """Atomically reserve up to n downloads; returns how many were granted."""
    u = (await session.execute(select(User).where(User.id == user_id).with_for_update())).scalar_one()
    today = utcnow().date()
    if u.usage_date != today:
        u.usage_date, u.usage_count = today, 0
    granted = max(0, min(n, limits_for(u).daily - u.usage_count))
    u.usage_count += granted
    return granted


async def refund_quota(session: AsyncSession, user_id: int, n: int) -> None:
    if n <= 0:
        return
    u = (await session.execute(select(User).where(User.id == user_id).with_for_update())).scalar_one()
    if u.usage_date == utcnow().date():
        u.usage_count = max(0, u.usage_count - n)


async def grant_premium(session: AsyncSession, user_id: int, days: int) -> User:
    u = (await session.execute(select(User).where(User.id == user_id).with_for_update())).scalar_one()
    base = u.premium_until if u.premium_until and u.premium_until > utcnow() else utcnow()
    u.premium_until = base + timedelta(days=days)
    return u


async def revoke_premium(session: AsyncSession, user_id: int) -> User:
    u = (await session.execute(select(User).where(User.id == user_id).with_for_update())).scalar_one()
    u.premium_until = None
    return u


# --------------------------- settings -------------------------------------
class ProviderPref(BaseModel):
    enabled: bool = True
    priority: int = Field(default=50, ge=0, le=1000)


class SettingsPatch(BaseModel):
    quality: Literal["low", "high", "lossless", "hifi"] | None = None
    delivery: Literal["telegram", "links"] | None = None
    zip_bundle: bool | None = None
    spectrogram: bool | None = None
    preview_card: bool | None = None
    captions: bool | None = None
    lang: Literal["en", "ru", "es", "de", "pt", "fr", "tr", "uk"] | None = None
    caption_style: Literal["none", "default", "detailed", "simple", "custom"] | None = None
    caption_custom: str | None = Field(default=None, max_length=400)
    results_view: Literal["buttons", "list"] | None = None
    provider_prefs: dict[str, ProviderPref] | None = None


class QualityLocked(PermissionError):
    pass


async def apply_settings(session: AsyncSession, user_id: int, patch: SettingsPatch, known: set[str]) -> User:
    u = (await session.execute(select(User).where(User.id == user_id).with_for_update())).scalar_one()
    data = patch.model_dump(exclude_none=True)
    if "quality" in data and is_locked(data["quality"], is_premium(u)):
        raise QualityLocked(f"{PRESETS[data['quality']].label} requires Premium")
    prefs = data.pop("provider_prefs", None)
    if "caption_custom" in data:
        data["caption_custom"] = data["caption_custom"].strip()
    for k, v in data.items():
        setattr(u, k, v)
    # `captions` (bool, legacy) and `caption_style` always agree
    if "caption_style" in data:
        u.captions = data["caption_style"] != "none"
    elif "captions" in data:
        if not data["captions"]:
            u.caption_style = "none"
        elif u.caption_style == "none":
            u.caption_style = "default"
    if prefs is not None:
        u.provider_prefs = {k: v for k, v in prefs.items() if k in known}
    return u


def effective_quality(u: User) -> str:
    """Never deliver a locked tier (e.g. after premium expired)."""
    return u.quality if not is_locked(u.quality, is_premium(u)) else settings.free_max_quality


def limits_payload() -> dict[str, Any]:
    return {"free": {"daily": settings.free_daily_limit, "batch": settings.free_batch_cap},
            "premium": {"daily": settings.premium_daily_limit, "batch": settings.premium_batch_cap}}


def plan_payload(u: User) -> dict[str, Any]:
    lim = limits_for(u)
    used = used_today(u)
    return {
        "premium": is_premium(u),
        "premium_until": u.premium_until.isoformat() + "Z" if u.premium_until else None,
        "daily_limit": lim.daily,
        "used_today": used,
        "remaining_today": max(0, lim.daily - used),
        "batch_cap": lim.batch,
    }
