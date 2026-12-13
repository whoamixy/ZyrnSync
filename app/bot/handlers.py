"""aiogram v3 handlers: /start /help /settings /quality /cancel /premium /privacy /dmca, search & link flow."""
from __future__ import annotations

import asyncio
import html
import logging

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery
from sqlalchemy import select

from ..config import settings
from ..db import session_scope
from ..models import Payment, User
from ..providers.base import Collection, ProviderError, Track
from ..providers.router import router as sources
from ..services import queue
from ..services.jobs import cancel_job, cancel_user_jobs, failed_tracks, submit
from ..services.quality import PRESETS
from ..services.users import (QualityLocked, SettingsPatch, apply_settings, grant_premium,
                              is_premium, limits_for, upsert_user, used_today)
from . import fmt
from . import keyboards as kb

log = logging.getLogger(__name__)
router = Router()

BRAND = settings.brand_name
PRIVACY = (f"🔐 <b>Privacy Info</b>\n\n"
           "📦 <b>What we store</b>\nTelegram ID, username, your settings, usage counters and cached file IDs of delivered tracks.\n\n"
           "🚫 <b>What we don't do</b>\nRead your other chats or sell data.\n\n"
           "🔎 <b>Searches</b>\nSearch text is sent to the enabled music sources to find results.\n\n"
           f"🗑 <b>Deletion</b>\nAsk any time: {html.escape(settings.privacy_email)}")
DMCA = (f"©️ <b>Copyright Support</b>\n\n"
        "🎼 This bot only delivers public-domain, Creative-Commons or operator-licensed audio and never bypasses DRM.\n\n"
        "📮 <b>Rights holder?</b> If a file infringes your rights, email "
        f"<b>{html.escape(settings.dmca_email)}</b> with:\n"
        "• the track link\n• proof of ownership\n• your contact details\n\n"
        "✅ Valid notices are actioned promptly and the cached file is removed.")
FALLBACK_ERR = f"{fmt.ic('warn')} Something went wrong while contacting the sources. Please retry."


class UserMiddleware(BaseMiddleware):
    """Upserts the user, blocks banned users, applies a tiny flood guard."""

    async def __call__(self, handler, event, data):
        tg = data.get("event_from_user")
        if tg is None or tg.is_bot:
            return await handler(event, data)
        async with session_scope() as s:
            user = await upsert_user(s, tg.id, tg.username, tg.full_name)
        if user.is_banned:
            if isinstance(event, CallbackQuery):
                await event.answer("⛔ Access restricted.", show_alert=True)
            elif isinstance(event, PreCheckoutQuery):
                await event.answer(ok=False, error_message="Access restricted.")
            elif isinstance(event, Message):
                await event.answer("⛔ Your access to this bot has been restricted.")
            return None
        if (isinstance(event, Message) and not event.successful_payment
                and not await queue.rate_limit(tg.id)):
            return None
        data["user"] = user
        return await handler(event, data)


router.message.outer_middleware(UserMiddleware())
router.callback_query.outer_middleware(UserMiddleware())
router.pre_checkout_query.outer_middleware(UserMiddleware())


def _plan_line(u: User) -> str:
    lim = limits_for(u)
    if is_premium(u):
        return f"{fmt.ic('star')} <b>Premium</b> until {u.premium_until:%Y-%m-%d} · {used_today(u)}/{lim.daily} today"
    return f"📊 <b>Free plan</b> · {used_today(u)}/{lim.daily} today · batch up to {lim.batch}"


async def _show(ev: Message | CallbackQuery, text: str, markup) -> None:
    """Send a screen: commands reply with a new message, buttons edit the current one in place."""
    if isinstance(ev, Message):
        await ev.answer(text, reply_markup=markup, disable_web_page_preview=True)
        return
    msg = ev.message
    if isinstance(msg, Message):
        try:
            await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
            return
        except TelegramBadRequest as e:
            if "not modified" in str(e).lower():
                return
        except TelegramAPIError:
            pass
        await msg.answer(text, reply_markup=markup, disable_web_page_preview=True)
    else:  # inaccessible/old message: write to the user's chat directly
        await ev.bot.send_message(ev.from_user.id, text, reply_markup=markup, disable_web_page_preview=True)


# --- screens (shared by /command and the inline buttons) ---
async def screen_home(ev, user: User) -> None:
    await _show(ev, f"🎵 <b>{html.escape(BRAND)}</b>\n<i>Open &amp; licensed music, delivered right here.</i>\n\n"
                    "🔎 Type a song, artist or album name\n"
                    "🔗 Or paste a track, album or playlist link\n"
                    "⬇️ Tap a result to download it\n\n"
                    f"{_plan_line(user)}", kb.home_kb())


async def screen_help(ev, user: User) -> None:
    await _show(ev, f"❓ <b>How to use {html.escape(BRAND)}</b>\n\n"
                    "🔎 <b>Search</b>  type a song or artist name\n"
                    "🔗 <b>Links</b>  paste a track, album, playlist or artist link\n"
                    "☑️ <b>Albums</b>  pick several tracks, then download\n\n"
                    "<b>Commands</b>\n"
                    "🚀 /start · Launch\n❓ /help · This guide\n⚙️ /settings · Your preferences\n"
                    "🎧 /quality · Audio quality\n⏹️ /cancel · Cancel downloads\n💎 /premium · Plans\n"
                    "🔐 /privacy · Privacy info\n©️ /dmca · Copyright support", kb.help_kb())


async def screen_settings(ev, user: User) -> None:
    await _show(ev, f"⚙️ <b>Settings</b>\n<i>Tap an option to change it.</i>\n\n{_plan_line(user)}", kb.settings_kb(user))


async def screen_quality(ev, user: User) -> None:
    await _show(ev, "🎧 <b>Audio Quality</b>\n<i>Pick the format you receive. ✅ = current, 🔒 = Premium.</i>",
                kb.quality_kb(user))


async def screen_premium(ev, user: User) -> None:
    await _show(ev, f"💎 <b>{html.escape(BRAND)} Premium</b>\n{_plan_line(user)}\n\n"
                    "🎼 Lossless &amp; Hi-Fi quality\n"
                    f"📥 {settings.premium_daily_limit} downloads a day · batches up to {settings.premium_batch_cap}\n"
                    "⚡ Priority queue\n🚫 No sponsor line\n\n"
                    f"Pay with Telegram Stars {fmt.ic('star')}",
                kb.premium_kb(PLANS["30"][0], PLANS["90"][0], is_premium(user)))


async def screen_privacy(ev, user: User) -> None:
    await _show(ev, PRIVACY, kb.legal_kb("privacy"))


async def screen_dmca(ev, user: User) -> None:
    await _show(ev, DMCA, kb.legal_kb("dmca"))


SCREENS = {"hm": screen_home, "hp": screen_help, "stg": screen_settings, "qm": screen_quality,
           "pm": screen_premium, "pv": screen_privacy, "dm": screen_dmca}


# ----------------------------- commands ------------------------------------
@router.message(CommandStart())
async def cmd_start(m: Message, user: User):
    await screen_home(m, user)


@router.message(Command("help"))
async def cmd_help(m: Message, user: User):
    await screen_help(m, user)


@router.message(Command("settings"))
async def cmd_settings(m: Message, user: User):
    await screen_settings(m, user)


@router.message(Command("quality"))
async def cmd_quality(m: Message, user: User):
    await screen_quality(m, user)


@router.message(Command("privacy"))
async def cmd_privacy(m: Message, user: User):
    await screen_privacy(m, user)


@router.message(Command("dmca"))
async def cmd_dmca(m: Message, user: User):
    await screen_dmca(m, user)


@router.message(Command("premium"))
async def cmd_premium(m: Message, user: User):
    await screen_premium(m, user)


@router.message(Command("cancel"))
async def cmd_cancel(m: Message):
    n = await cancel_user_jobs(m.bot, m.from_user.id)
    await m.answer(f"⏹️ <b>Cancelling {n} download{'s' if n != 1 else ''}…</b>\nProgress messages update in a moment."
                   if n else "✅ <b>Nothing to cancel</b>\nYou have no active downloads.",
                   reply_markup=kb.only_nav_kb())


# ----------------------------- inline navigation ---------------------------
@router.callback_query(F.data.in_(set(SCREENS)))
async def cb_screen(c: CallbackQuery, user: User):
    await c.answer()
    await SCREENS[c.data](c, user)


@router.callback_query(F.data == "cl")
async def cb_close(c: CallbackQuery):
    await c.answer()
    try:
        if isinstance(c.message, Message):
            await c.message.delete()
    except TelegramAPIError:
        pass  # older than 48h or already deleted


_TOGGLES = {  # callback key -> (User attribute, value cycle)
    "delivery": ("delivery", ("telegram", "links")), "view": ("results_view", ("buttons", "list")),
    "zip": ("zip_bundle", (False, True)), "card": ("preview_card", (False, True)),
    "caps": ("captions", (False, True)), "spec": ("spectrogram", (False, True)),
}


@router.callback_query(F.data.startswith("st:"))
async def cb_setting(c: CallbackQuery, user: User):
    spec = _TOGGLES.get(c.data[3:])
    if not spec:
        return await c.answer()
    attr, cycle = spec
    new = cycle[1] if getattr(user, attr) == cycle[0] else cycle[0]
    try:
        async with session_scope() as s:
            u = await apply_settings(s, c.from_user.id, SettingsPatch(**{attr: new}), set())
    except Exception:  # noqa: BLE001
        log.exception("settings update failed")
        return await c.answer("⚠️ Couldn't save that. Try again.", show_alert=True)
    await c.answer("Saved ✅")
    await screen_settings(c, u)


@router.callback_query(F.data.startswith("q:"))
async def cb_quality(c: CallbackQuery):
    key = c.data[2:]
    if key not in PRESETS:
        return await c.answer()
    try:
        async with session_scope() as s:
            u = await apply_settings(s, c.from_user.id, SettingsPatch(quality=key), set())
    except QualityLocked:
        return await c.answer("🔒 Premium feature. Tap 💎 Unlock Hi-Fi or use /premium", show_alert=True)
    await c.answer(f"Quality: {PRESETS[key].label} ✅")
    await screen_quality(c, u)


@router.callback_query(F.data.startswith("c:"))
async def cb_cancel(c: CallbackQuery):
    ok = await cancel_job(c.bot, c.data[2:], c.from_user.id)
    await c.answer("⏹️ Cancelling…" if ok else "Already finished.")


# ----------------------------- premium (Stars) -----------------------------
PLANS = {"30": (settings.stars_price_30d, 30), "90": (settings.stars_price_90d, 90)}


async def send_invoice(bot, chat_id: int, days: str):
    price, d = PLANS[days]
    await bot.send_invoice(
        chat_id, title=f"{BRAND} Premium · {d} days",
        description="Lossless/Hi-Fi, bigger daily limit, priority queue, no sponsor line.",
        payload=f"premium:{days}", currency="XTR", prices=[LabeledPrice(label=f"Premium {d}d", amount=price)],
        provider_token="")


@router.callback_query(F.data.startswith("inv:"))
async def cb_invoice(c: CallbackQuery):
    if c.data[4:] not in PLANS:
        return await c.answer()
    await c.answer("Opening checkout…")
    await send_invoice(c.bot, c.from_user.id, c.data[4:])


@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    ok = q.invoice_payload.startswith("premium:") and q.invoice_payload[8:] in PLANS and q.currency == "XTR"
    await q.answer(ok=ok, error_message=None if ok else "Unknown product")


@router.message(F.successful_payment)
async def paid(m: Message):
    sp = m.successful_payment
    days = PLANS.get(sp.invoice_payload.split(":")[-1], (0, 30))[1]
    async with session_scope() as s:
        dup = (await s.execute(select(Payment.id).where(Payment.charge_id == sp.telegram_payment_charge_id))).first()
        if dup:
            return  # idempotent
        s.add(Payment(user_id=m.from_user.id, charge_id=sp.telegram_payment_charge_id,
                      amount=sp.total_amount, currency=sp.currency, days=days))
        u = await grant_premium(s, m.from_user.id, days)
    await m.answer(f"{fmt.ic('ok')} <b>Premium active</b> until <b>{u.premium_until:%Y-%m-%d}</b>. Thank you! 💎",
                   reply_markup=kb.only_nav_kb())


# ----------------------------- search / links ------------------------------
def card_caption(col: Collection) -> str:
    return fmt.collection_card(col.title, col.artist, col.total_tracks, col.source_note, col.blocked, col.unmatched)


async def _start(m: Message, tracks: list[Track], title: str, uid: int) -> None:
    ok, msg = await submit(m.bot, uid, m.chat.id, tracks, title)
    if msg:
        await m.answer((f"{fmt.ic('info')} " if ok else "⚠️ ") + html.escape(msg), reply_markup=None if ok else kb.only_nav_kb())


LOOKUP_TIMEOUT = 45  # whole lookup (link resolve + metadata matching) never hangs the chat


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(m: Message, user: User):
    text = m.text.strip()
    urls = sources.extract_urls(text)
    wait = await m.answer(f"{fmt.ic('find')} <b>Searching…</b>")
    try:
        if urls:
            col = await asyncio.wait_for(sources.resolve_link(urls[0], user.provider_prefs), LOOKUP_TIMEOUT)
        else:
            res = await asyncio.wait_for(sources.search(text, user.provider_prefs, limit=16), LOOKUP_TIMEOUT)
            if not res:
                return await wait.edit_text(f"😕 <b>No results for “{html.escape(fmt.clip(text, 40))}”</b>\n"
                                            "Only open &amp; licensed sources are searched. Try different keywords.",
                                            reply_markup=kb.only_nav_kb())
            col = Collection("router", "search", text[:40], f"Results for “{fmt.clip(text, 40)}”", "", "", res,
                             "Open & licensed sources only")
    except ProviderError as e:
        return await wait.edit_text(f"{fmt.ic('warn')} {html.escape(str(e))}")
    except asyncio.TimeoutError:
        return await wait.edit_text(f"{fmt.ic('warn')} The sources are slow right now. Please try again in a minute.")
    except Exception:  # noqa: BLE001
        log.exception("lookup failed")
        return await wait.edit_text(FALLBACK_ERR)
    await wait.delete()

    key = await queue.put_blob(col.to_dict())
    if col.kind == "search":
        text_out = _search_text(col, 0, user.results_view)
        return await m.answer(text_out, reply_markup=kb.picker_kb(key, col.tracks, 0, set(), True, user.results_view))
    auto = col.kind == "track" or not user.preview_card  # single tracks / preview off: start right away
    if user.preview_card:
        caption = card_caption(col)
        markup = None if auto else kb.collection_card_kb(key, col.total_tracks)
        sent = False
        if col.cover_url and col.cover_url.startswith("http"):
            try:
                await m.answer_photo(col.cover_url, caption=caption, reply_markup=markup)
                sent = True
            except TelegramAPIError:
                pass
        if not sent:
            await m.answer(caption, reply_markup=markup)
    if auto:
        await _start(m, col.tracks, col.title, m.from_user.id)


def _search_text(col: Collection, page: int, view: str) -> str:
    if view == "list":
        return fmt.results_text(col.title, col.tracks, page, kb.PER_PAGE)
    pages = max(1, -(-len(col.tracks) // kb.PER_PAGE))
    return (f"{fmt.ic('find')} <b>{html.escape(fmt.clip(col.title, 48))}</b>\n"
            f"<i>{len(col.tracks)} results · page {page + 1} / {pages} · tap a track to download</i>")


async def _load(c: CallbackQuery, key: str) -> Collection | None:
    data = await queue.get_blob(key)
    if not data:
        await c.answer("⌛ This list expired. Send the name or link again.", show_alert=True)
        return None
    return Collection.from_dict(data)


async def _launch(c: CallbackQuery, tracks: list[Track], title: str) -> None:
    await c.answer("⏳ Starting…")  # answer first: the spinner must never outlive Telegram's ~15 s callback window
    chat_id = c.message.chat.id if c.message else c.from_user.id
    ok, msg = await submit(c.bot, c.from_user.id, chat_id, tracks, title)
    if msg:
        await c.bot.send_message(chat_id, (f"{fmt.ic('info')} " if ok else "⚠️ ") + html.escape(msg),
                                 reply_markup=None if ok else kb.only_nav_kb())


@router.callback_query(F.data.startswith("da:"))
async def cb_all(c: CallbackQuery):
    if col := await _load(c, c.data[3:]):
        await _launch(c, col.tracks, col.title)


@router.callback_query(F.data.startswith("d:"))
async def cb_selected(c: CallbackQuery):
    key = c.data[2:]
    if col := await _load(c, key):
        sel = sorted(await queue.get_selected(key))
        if not sel:
            return await c.answer("☑️ Select at least one track first.", show_alert=True)
        await _launch(c, [col.tracks[i] for i in sel if i < len(col.tracks)], col.title)


@router.callback_query(F.data.startswith("t:"))
async def cb_single(c: CallbackQuery):
    _, key, idx = c.data.split(":")
    if col := await _load(c, key):
        if int(idx) < len(col.tracks):
            t = col.tracks[int(idx)]
            await _launch(c, [t], t.title)
        else:
            await c.answer()


@router.callback_query(F.data.startswith("rt:"))
async def cb_retry(c: CallbackQuery):
    """Re-queue only the tracks that failed in a finished job (owner only, double-tap safe)."""
    job_id = c.data[3:]
    from ..redis_client import get_redis
    if not await get_redis().set(f"retry:{job_id}", "1", nx=True, ex=45):
        return await c.answer("Already retrying.")
    title, tracks = await failed_tracks(job_id, c.from_user.id)
    if not tracks:
        await get_redis().delete(f"retry:{job_id}")
        return await c.answer("Nothing to retry.", show_alert=True)
    await _launch(c, tracks, title)


async def _render(c: CallbackQuery, key: str, page: int, user: User) -> None:
    col = await _load(c, key)
    if not col:
        return
    await c.answer()
    sel = await queue.get_selected(key)
    search = col.kind == "search"
    markup = kb.picker_kb(key, col.tracks, page, sel, search, user.results_view)
    try:
        if search:
            await c.message.edit_text(_search_text(col, page, user.results_view), reply_markup=markup)
        else:
            await c.message.edit_reply_markup(reply_markup=markup)
    except TelegramAPIError:
        pass


@router.callback_query(F.data.startswith("p:"))
async def cb_page(c: CallbackQuery, user: User):
    _, key, page = c.data.split(":")
    await _render(c, key, int(page), user)


@router.callback_query(F.data.startswith("s:"))
async def cb_toggle(c: CallbackQuery, user: User):
    _, key, idx, page = c.data.split(":")
    await queue.toggle_selected(key, int(idx))
    await _render(c, key, int(page), user)


@router.callback_query(F.data.startswith("sa:") | F.data.startswith("sc:"))
async def cb_sel_all(c: CallbackQuery, user: User):
    op, key, page = c.data.split(":")
    if col := await _load(c, key):
        await queue.set_selected(key, set(range(len(col.tracks))) if op == "sa" else set())
        await _render(c, key, int(page), user)


@router.callback_query(F.data == "x")
async def cb_noop(c: CallbackQuery):
    await c.answer()


# ----------------------------- fallbacks (never fail silently) --------------
@router.message(F.text.startswith("/"))
async def unknown_command(m: Message):
    await m.answer("❓ <b>Unknown command</b>\nUse the menu below or send a song name to search.",
                   reply_markup=kb.help_kb())


@router.message(~F.text & ~F.successful_payment)
async def non_text(m: Message):
    await m.answer("🔎 Send a <b>song name</b> or a <b>link</b> to get started.", reply_markup=kb.only_nav_kb())
