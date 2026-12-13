"""Inline keyboards. All callback_data values are short (<= ~24 bytes; Telegram's hard limit is 64)."""
from __future__ import annotations

from aiogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup as M, WebAppInfo

from ..config import settings
from ..models import User
from ..providers.base import Track
from ..services.quality import PRESETS, is_locked
from ..services.users import effective_quality, is_premium
from . import fmt

PER_PAGE = 8


def webapp_button(text: str = "Open settings") -> B:
    return B(text=text, web_app=WebAppInfo(url=f"{settings.public_base_url.rstrip('/')}/app/"))


def quality_kb(user: User) -> M:
    prem, cur = is_premium(user), effective_quality(user)
    rows = []
    for p in PRESETS.values():
        lock = is_locked(p.key, prem)
        mark = "✓ " if p.key == cur else ""
        rows.append([B(text=f"{mark}{p.label} · {p.sub}{' 🔒' if lock else ''}"[:60], callback_data=f"q:{p.key}")])
    rows.append([webapp_button("More settings")])
    return M(inline_keyboard=rows)


def start_kb() -> M:
    return M(inline_keyboard=[[webapp_button(f"Open {settings.brand_name}")],
                              [B(text="Quality", callback_data="qm"), B(text="Premium", callback_data="pm")]])


def collection_card_kb(key: str, total: int) -> M:
    return M(inline_keyboard=[[B(text=f"Download all ({total})", callback_data=f"da:{key}")],
                              [B(text="Select tracks", callback_data=f"p:{key}:0")]])


def retry_kb(job_id: str, n: int) -> M:
    return M(inline_keyboard=[[B(text=f"Retry failed ({n})", callback_data=f"rt:{job_id}")]])


def _nav(key: str, page: int, pages: int) -> list[B]:
    nav = []
    if page > 0:
        nav.append(B(text="‹ Prev", callback_data=f"p:{key}:{page - 1}"))
    nav.append(B(text=f"{page + 1}/{pages}", callback_data="x"))
    if page < pages - 1:
        nav.append(B(text="Next ›", callback_data=f"p:{key}:{page + 1}"))
    return nav


def picker_kb(key: str, tracks: list[Track], page: int, selected: set[int], search_mode: bool,
              view: str = "buttons") -> M:
    pages = max(1, -(-len(tracks) // PER_PAGE))
    page = max(0, min(page, pages - 1))
    lo, hi = page * PER_PAGE, min(len(tracks), (page + 1) * PER_PAGE)
    rows: list[list[B]] = []
    if search_mode and view == "list":  # the list itself is in the message text; keep the keyboard tiny
        nums = [B(text=str(i + 1), callback_data=f"t:{key}:{i}") for i in range(lo, hi)]
        rows += [nums[k:k + 4] for k in range(0, len(nums), 4)]
    else:
        for i in range(lo, hi):
            t = tracks[i]
            label = fmt.track_label(t.artist, t.title, 44)
            if search_mode:
                rows.append([B(text=label, callback_data=f"t:{key}:{i}")])
            else:
                rows.append([B(text=f"{'☑' if i in selected else '☐'} {i + 1}. {label}"[:56],
                               callback_data=f"s:{key}:{i}:{page}")])
    if pages > 1:
        rows.append(_nav(key, page, pages))
    if not search_mode:
        rows.append([B(text="Select all", callback_data=f"sa:{key}:{page}"),
                     B(text="Clear", callback_data=f"sc:{key}:{page}")])
        rows.append([B(text=f"Download selected ({len(selected)})", callback_data=f"d:{key}")])
        rows.append([B(text=f"Download all ({len(tracks)})", callback_data=f"da:{key}")])
    return M(inline_keyboard=rows)
