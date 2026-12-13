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


def _https_base() -> str | None:
    """Telegram rejects Web App / URL buttons that are not public https URLs (the whole message then fails)."""
    base = settings.public_base_url.rstrip("/")
    host = base.split("://", 1)[-1].split("/", 1)[0].split(":")[0]
    ok = base.startswith("https://") and host not in ("localhost", "127.0.0.1", "0.0.0.0")
    return base if ok else None


def webapp_button(text: str = "🌐 Open Mini App") -> B | None:
    base = _https_base()
    return B(text=text, web_app=WebAppInfo(url=f"{base}/app/")) if base else None


def url_button(text: str, path: str) -> B | None:
    base = _https_base()
    return B(text=text, url=f"{base}{path}") if base else None


def _rows(*rows) -> M:
    """Build a keyboard, dropping buttons that are None (e.g. Mini App when no https URL is configured)."""
    out = [[b for b in r if b is not None] for r in rows]
    return M(inline_keyboard=[r for r in out if r])


def nav_row(home: bool = True) -> list[B]:
    return ([B(text="🏠 Menu", callback_data="hm")] if home else []) + [B(text="✖️ Close", callback_data="cl")]


def home_kb() -> M:
    return _rows([B(text="🎧 Quality", callback_data="qm"), B(text="⚙️ Settings", callback_data="stg")],
                 [B(text="💎 Premium", callback_data="pm"), B(text="❓ Help", callback_data="hp")],
                 [webapp_button(f"🌐 Open {settings.brand_name}")])


start_kb = home_kb  # backwards compatible name


def help_kb() -> M:
    return _rows([B(text="🎧 Quality", callback_data="qm"), B(text="⚙️ Settings", callback_data="stg")],
                 [B(text="🔐 Privacy", callback_data="pv"), B(text="©️ Copyright", callback_data="dm")],
                 nav_row())


def quality_kb(user: User) -> M:
    prem, cur = is_premium(user), effective_quality(user)
    rows = []
    for p in PRESETS.values():
        lock = is_locked(p.key, prem)
        mark = "✅ " if p.key == cur else ("🔒 " if lock else "▫️ ")
        rows.append([B(text=f"{mark}{p.label} · {p.sub}"[:60], callback_data=f"q:{p.key}")])
    if not prem:
        rows.append([B(text="💎 Unlock Hi-Fi", callback_data="pm")])
    rows.append([webapp_button("🌐 More settings")])
    rows.append([B(text="⚙️ Settings", callback_data="stg")] + nav_row())
    return _rows(*rows)


def settings_kb(u: User) -> M:
    onoff = lambda v: "On" if v else "Off"  # noqa: E731
    return _rows(
        [B(text=f"🎧 Quality: {PRESETS[effective_quality(u)].label}", callback_data="qm")],
        [B(text=f"📤 Delivery: {'Telegram' if u.delivery == 'telegram' else 'Links'}", callback_data="st:delivery"),
         B(text=f"🗜 ZIP: {onoff(u.zip_bundle)}", callback_data="st:zip")],
        [B(text=f"🖼 Cards: {onoff(u.preview_card)}", callback_data="st:card"),
         B(text=f"📝 Captions: {onoff(u.captions)}", callback_data="st:caps")],
        [B(text=f"📋 Results: {'Buttons' if u.results_view == 'buttons' else 'List'}", callback_data="st:view"),
         B(text=f"📊 Spectrogram: {onoff(u.spectrogram)}", callback_data="st:spec")],
        [webapp_button("🌐 More settings")],
        nav_row())


def premium_kb(p30: int, p90: int, active: bool = False) -> M:
    verb = "Extend" if active else "Get"
    return _rows([B(text=f"⭐ {verb} 30 days · {p30} Stars", callback_data="inv:30")],
                 [B(text=f"🌟 {verb} 90 days · {p90} Stars", callback_data="inv:90")],
                 nav_row())


def legal_kb(anchor: str) -> M:
    return _rows([url_button("📄 Read full text", f"/app/legal.html#{anchor}")], nav_row())


def only_nav_kb() -> M:
    return _rows(nav_row())


def collection_card_kb(key: str, total: int) -> M:
    return M(inline_keyboard=[[B(text=f"⬇️ Download all ({total})", callback_data=f"da:{key}")],
                              [B(text="☑️ Select tracks", callback_data=f"p:{key}:0")],
                              [B(text="✖️ Close", callback_data="cl")]])


def retry_kb(job_id: str, n: int) -> M:
    return M(inline_keyboard=[[B(text=f"🔄 Retry failed ({n})", callback_data=f"rt:{job_id}")]])


def _nav(key: str, page: int, pages: int) -> list[B]:
    """◀️  1 / 10  ▶️ (an inert “·” marks the first/last page)."""
    prev = B(text="◀️", callback_data=f"p:{key}:{page - 1}") if page > 0 else B(text="·", callback_data="x")
    nxt = B(text="▶️", callback_data=f"p:{key}:{page + 1}") if page < pages - 1 else B(text="·", callback_data="x")
    return [prev, B(text=f"{page + 1} / {pages}", callback_data="x"), nxt]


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
            label = "🎵 " + fmt.track_label(t.artist, t.title, 42)
            if search_mode:
                rows.append([B(text=label, callback_data=f"t:{key}:{i}")])
            else:
                rows.append([B(text=f"{'☑' if i in selected else '☐'} {i + 1}. {label}"[:56],
                               callback_data=f"s:{key}:{i}:{page}")])
    rows.append(_nav(key, page, pages))
    if not search_mode:
        rows.append([B(text="☑️ Select all", callback_data=f"sa:{key}:{page}"),
                     B(text="🧹 Clear", callback_data=f"sc:{key}:{page}")])
        rows.append([B(text=f"⬇️ Download selected ({len(selected)})", callback_data=f"d:{key}")])
        rows.append([B(text=f"📥 Download all ({len(tracks)})", callback_data=f"da:{key}")])
    rows.append([B(text="✖️ Close", callback_data="cl")])
    return M(inline_keyboard=rows)
