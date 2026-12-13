"""Compact chat formatting: icons, captions, result lists. Pure functions (no aiogram import).

Emoji policy: Unicode emoji are static in Telegram chats (they never animate by themselves). The bot
uses a tiny fixed set for *status* only, and none inside audio captions. Animated icons need Telegram
custom emoji: set CUSTOM_EMOJI_IDS='{"ok":"<id>"}' and `ic()` emits <tg-emoji>; the Unicode char stays
as the required fallback. Custom emoji are only rendered for bots Telegram allows to use them, so it is
off by default; verify it on your bot before relying on it.
"""
from __future__ import annotations

import html
import json
import re

from ..config import settings

ICONS = {"ok": "✅", "warn": "⚠️", "wait": "⏳", "stop": "⛔", "star": "⭐", "find": "🔎", "cancel": "🛑",
         "dl": "⬇️", "info": "ℹ️"}
CAPTION_STYLES = ("none", "default", "detailed", "simple", "custom")
CUSTOM_KEYS = ("title", "artist", "album", "duration", "format", "source", "licence")
CAPTION_LIMIT = 1000  # Telegram caps captions at 1024 characters
_KEY_RE = re.compile(r"\{(\w+)\}")


def _custom_ids() -> dict:
    try:
        d = json.loads(settings.custom_emoji_ids or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def ic(name: str) -> str:
    ch = ICONS[name]
    cid = _custom_ids().get(name)
    return f'<tg-emoji emoji-id="{html.escape(str(cid), quote=True)}">{ch}</tg-emoji>' if cid else ch


def esc(s: object) -> str:
    return html.escape(str(s if s is not None else ""), quote=False)


def clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", (s or "")).strip()
    return s if len(s) <= n else s[:max(0, n - 1)].rstrip() + "…"


def fmt_duration(sec: int | float | None) -> str:
    sec = int(sec or 0)
    if sec <= 0:
        return ""
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(n: int) -> str:
    return f"{n / 2**20:.1f} MB" if n >= 2**20 else f"{max(1, n // 1024)} KB"


def fit_lines(lines: list[str], limit: int = CAPTION_LIMIT) -> str:
    """Join whole lines until the limit; never cuts inside an HTML tag or entity."""
    out, size = [], 0
    for ln in lines:
        add = len(ln) + (1 if out else 0)
        if size + add > limit:
            break
        out.append(ln)
        size += add
    return "\n".join(out)


def render_custom(template: str, fields: dict[str, str]) -> list[str]:
    """User template -> escaped lines. Unknown {keys} are kept literally; empty lines are dropped."""
    lines = []
    for raw in (template or "").replace("\r", "").split("\n"):
        parts, last = [], 0
        for m in _KEY_RE.finditer(raw):
            parts.append(esc(raw[last:m.start()]))
            parts.append(esc(fields[m.group(1)]) if m.group(1) in fields else esc(m.group(0)))
            last = m.end()
        parts.append(esc(raw[last:]))
        line = "".join(parts).strip()
        if re.sub(r"[\s·•|,\-–—]+", "", html.unescape(re.sub(r"<[^>]+>", "", line))):
            lines.append(line)
    return lines


def caption(*, title: str, artist: str = "", album: str = "", duration: int = 0, detail: str = "",
            note: str = "", licence: str = "", source: str = "", style: str = "default",
            custom: str = "") -> str | None:
    """Audio caption for a mobile bubble. None = send without caption."""
    if style == "none":
        return None
    if style == "simple":
        lines = [f"<b>{esc(clip(title, 80))}</b>"] + ([esc(clip(artist, 80))] if artist else [])
        return fit_lines(lines)
    if style == "custom" and (custom or "").strip():
        f = {"title": clip(title, 120), "artist": clip(artist, 120), "album": clip(album, 120),
             "duration": fmt_duration(duration), "format": detail, "source": source, "licence": licence}
        return fit_lines(render_custom(custom, f)) or None
    meta = " · ".join(x for x in (clip(artist, 60), clip(album, 60)) if x)
    lines = [f"<b>{esc(clip(title, 80))}</b>"]
    if meta:
        lines.append(esc(meta))
    tech = " · ".join(x for x in (detail, fmt_duration(duration) if style == "detailed" else "") if x)
    if tech:
        lines.append(esc(tech))
    if note:
        lines.append(f"<i>{esc(clip(note, 160))}</i>")
    if style == "detailed":
        extra = " · ".join(x for x in (licence, source) if x)
        if extra:
            lines.append(esc(clip(extra, 120)))
    return fit_lines(lines)


def track_label(artist: str, title: str, width: int = 46) -> str:
    return clip(f"{artist} – {title}" if artist else title, width)


def results_text(heading: str, tracks: list, page: int, per_page: int = 8) -> str:
    """'List' mode: one compact numbered line per track (kept short enough for a phone bubble)."""
    pages = max(1, -(-len(tracks) // per_page))
    page = max(0, min(page, pages - 1))
    head = f"{ic('find')} <b>{esc(clip(heading, 48))}</b>\n<i>{len(tracks)} results · page {page + 1} / {pages}</i>"
    rows = []
    for i in range(page * per_page, min(len(tracks), (page + 1) * per_page)):
        t = tracks[i]
        dur = fmt_duration(t.duration)
        rows.append(f"{i + 1}. <b>{esc(clip(t.title, 34))}</b> · {esc(clip(t.artist, 22))}" + (f" · {dur}" if dur else ""))
    return head + "\n\n" + "\n".join(rows) + "\n\n👇 Tap a number to download."


def collection_card(title: str, artist: str, total: int, note: str = "", blocked: int = 0,
                    unmatched: list[str] | None = None) -> str:
    lines = [f"<b>{esc(clip(title, 80))}</b>"]
    lines.append(esc(" · ".join(x for x in (clip(artist, 50), f"{total} track{'s' if total != 1 else ''}") if x)))
    if note:
        lines.append(esc(clip(note, 120)))
    if blocked:
        lines.append(f"{ic('stop')} {blocked} hidden: licence doesn't allow delivery")
    if unmatched:
        more = f" +{len(unmatched) - 2}" if len(unmatched) > 2 else ""
        lines.append(f"{ic('warn')} No licensed copy: {esc(clip(', '.join(unmatched[:2]), 80))}{more}")
    return fit_lines(lines)


def friendly_error(e: BaseException) -> str:
    """Short, actionable reason for a failed track (never a traceback or raw URL)."""
    n = type(e).__name__
    if isinstance(e, TimeoutError) or n in ("TimeoutError", "TimeoutException", "ReadTimeout", "ConnectTimeout"):
        return "source timed out; tap Retry"
    if n in ("TransportError", "ConnectError", "ReadError", "RemoteProtocolError", "NetworkError"):
        return "network error reaching the source; tap Retry"
    if n == "MediaError":
        return "the audio file couldn't be read or converted"
    msg = str(e).strip()
    return clip(msg, 90) if n == "ProviderError" and msg else "unexpected error; tap Retry"
