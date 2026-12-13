"""aiogram v3 handlers: /start /quality /cancel /premium /privacy /dmca, search & link flow."""
from __future__ import annotations

import asyncio
import html
import logging

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, Message,
                           PreCheckoutQuery)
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
PRIVACY = (f"<b>{html.escape(BRAND)} privacy</b>\nWe store your Telegram ID, username, settings, usage counters and the "
           "cached Telegram file IDs of delivered tracks. We don't read your other chats and never sell data. "
           "Search text is sent to the enabled music sources to find results. Ask for deletion any time: "
           f"{html.escape(settings.privacy_email)}")
DMCA = (f"<b>{html.escape(BRAND)} · DMCA / takedown</b>\nThis bot only delivers public-domain, Creative-Commons or "
        "operator-licensed audio, and never bypasses DRM. If you're a rights holder and believe a file "
        f"infringes your rights, email <b>{html.escape(settings.dmca_email)}</b> with the track link, proof of "
        "ownership and your contact details. Valid notices are actioned promptly and the cached file is removed.")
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
        return f"{fmt.ic('star')} Premium until {u.premium_until:%Y-%m-%d} · {used_today(u)}/{lim.daily} today"
    return f"Free plan · {used_today(u)}/{lim.daily} today · batch up to {lim.batch}"


# ----------------------------- commands ------------------------------------
@router.message(CommandStart())
async def cmd_start(m: Message, user: User):
    await m.answer(
        f"<b>{html.escape(BRAND)}</b>\nSend a track, album, playlist or artist link, or just type a song name.\n\n"
        "Sources: Jamendo, Audius, Internet Archive (open and licensed audio). Spotify and Apple Music links "
        "only <i>identify</i> a track so it can be matched to a licensed copy.\n\n"
        f"{_plan_line(user)}\n/quality · /premium · /cancel · /privacy · /dmca",
        reply_markup=kb.start_kb())


@router.message(Command("quality"))
async def cmd_quality(m: Message, user: User):
    await m.answer("<b>Audio quality</b>\nSynced with the Mini App.",
                   reply_markup=kb.quality_kb(user))


@router.callback_query(F.data == "qm")
async def cb_quality_menu(c: CallbackQuery, user: User):
    await c.answer()
    await c.message.answer("<b>Audio quality</b>", reply_markup=kb.quality_kb(user))


@router.callback_query(F.data.startswith("q:"))
async def cb_quality(c: CallbackQuery):
    key = c.data[2:]
    if key not in PRESETS:
        return await c.answer()
    try:
        async with session_scope() as s:
            u = await apply_settings(s, c.from_user.id, SettingsPatch(quality=key), set())
    except QualityLocked:
        return await c.answer("🔒 Premium feature — see /premium", show_alert=True)
    try:
        await c.message.edit_reply_markup(reply_markup=kb.quality_kb(u))
    except TelegramAPIError:
        pass
    await c.answer(f"Quality: {PRESETS[key].label}")


@router.message(Command("cancel"))
async def cmd_cancel(m: Message):
    n = await cancel_user_jobs(m.bot, m.from_user.id)
    await m.answer(f"{fmt.ic('cancel')} Cancelling…" if n else "Nothing to cancel.")


@router.callback_query(F.data.startswith("c:"))
async def cb_cancel(c: CallbackQuery):
    ok = await cancel_job(c.bot, c.data[2:], c.from_user.id)
    await c.answer("Cancelling…" if ok else "Already finished.")


@router.message(Command("privacy"))
async def cmd_privacy(m: Message):
    await m.answer(PRIVACY + f"\n\n{settings.public_base_url.rstrip('/')}/app/legal.html#privacy")


@router.message(Command("dmca"))
async def cmd_dmca(m: Message):
    await m.answer(DMCA)


# ----------------------------- premium (Stars) -----------------------------
PLANS = {"30": (settings.stars_price_30d, 30), "90": (settings.stars_price_90d, 90)}


async def send_invoice(m: Message, days: str):
    price, d = PLANS[days]
    await m.answer_invoice(
        title=f"{BRAND} Premium · {d} days", description="Lossless/Hi-Fi, bigger daily limit, priority queue, no sponsor line.",
        payload=f"premium:{days}", currency="XTR", prices=[LabeledPrice(label=f"Premium {d}d", amount=price)],
        provider_token="")


@router.message(Command("premium"))
async def cmd_premium(m: Message, user: User):
    await m.answer(f"<b>{html.escape(BRAND)} Premium</b>\n{_plan_line(user)}\n\nLossless and Hi-Fi quality\n"
                   f"{settings.premium_daily_limit} downloads a day, batches up to {settings.premium_batch_cap}\n"
                   f"Priority queue, no sponsor line\n\nPay with Telegram Stars {fmt.ic('star')}",
                   reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                       [InlineKeyboardButton(text=f"30 days · {PLANS['30'][0]} Stars", callback_data="inv:30")],
                       [InlineKeyboardButton(text=f"90 days · {PLANS['90'][0]} Stars", callback_data="inv:90")]]))


@router.callback_query(F.data == "pm")
async def cb_premium_menu(c: CallbackQuery, user: User):
    await c.answer()
    await cmd_premium(c.message, user)


@router.callback_query(F.data.startswith("inv:"))
async def cb_invoice(c: CallbackQuery):
    await c.answer()
    if c.data[4:] in PLANS:
        await send_invoice(c.message, c.data[4:])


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
    await m.answer(f"{fmt.ic('ok')} Premium active until <b>{u.premium_until:%Y-%m-%d}</b>. Thank you!")


# ----------------------------- search / links ------------------------------
def card_caption(col: Collection) -> str:
    return fmt.collection_card(col.title, col.artist, col.total_tracks, col.source_note, col.blocked, col.unmatched)


async def _start(m: Message, tracks: list[Track], title: str, uid: int) -> None:
    ok, msg = await submit(m.bot, uid, m.chat.id, tracks, title)
    if msg:
        await m.answer((f"{fmt.ic('info')} " if ok else "") + msg)


LOOKUP_TIMEOUT = 45  # whole lookup (link resolve + metadata matching) never hangs the chat


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(m: Message, user: User):
    await _lookup(m, user, m.text.strip())


@router.message(Command("s"))
async def cmd_search(m: Message, user: User, command: CommandObject):
    text = (command.args or "").strip()
    if not text:
        return await m.answer("Usage: <code>/s song or artist</code> (or just send a link / song name).")
    await _lookup(m, user, text)


@router.message(Command("help"))
async def cmd_help(m: Message):
    await m.answer(
        f"<b>How to use {html.escape(BRAND)}</b>\n"
        "1. Type a song name, or use <code>/s name</code>, or paste a track / album / playlist / artist link.\n"
        "2. Tap a result to download it. Albums and playlists show a card first.\n"
        "3. /quality picks the audio quality, /settings opens the Mini App.\n"
        "4. /cancel stops active downloads.\n\n"
        "/premium · /donate · /privacy · /dmca")


@router.message(Command("settings"))
async def cmd_settings(m: Message, user: User):
    if settings.public_base_url.startswith("https://"):
        return await m.answer("<b>Settings</b>\nOpen the Mini App to manage quality, delivery, captions and sources.",
                              reply_markup=InlineKeyboardMarkup(inline_keyboard=[[kb.webapp_button()]]))
    await m.answer("<b>Audio quality</b>", reply_markup=kb.quality_kb(user))


@router.message(Command("donate"))
async def cmd_donate(m: Message):
    contact = (f"@{settings.support_telegram.lstrip('@')}" if settings.support_telegram
               else settings.support_email or "the operator")
    await m.answer(f"Thanks for wanting to support {html.escape(BRAND)}!\nTo donate, contact {html.escape(contact)}. "
                   "Or get /premium with Telegram Stars, which also funds the bot.")


async def _lookup(m: Message, user: User, text: str) -> None:
    urls = sources.extract_urls(text)
    wait = await m.answer(f"{fmt.ic('find')} Looking that up…")
    try:
        if urls:
            col = await asyncio.wait_for(sources.resolve_link(urls[0], user.provider_prefs), LOOKUP_TIMEOUT)
        else:
            res = await asyncio.wait_for(sources.search(text, user.provider_prefs, limit=16), LOOKUP_TIMEOUT)
            if not res:
                return await wait.edit_text("No openly-licensed or licensed results. Try different keywords.")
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
        text_out = (fmt.results_text(col.title, col.tracks, 0, kb.PER_PAGE) if user.results_view == "list"
                    else f"{fmt.ic('find')} <b>{html.escape(fmt.clip(col.title, 48))}</b>\nTap a track to download:")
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


async def _load(c: CallbackQuery, key: str) -> Collection | None:
    data = await queue.get_blob(key)
    if not data:
        await c.answer("This list expired. Send the link again.", show_alert=True)
        return None
    return Collection.from_dict(data)


async def _launch(c: CallbackQuery, tracks: list[Track], title: str) -> None:
    ok, msg = await submit(c.bot, c.from_user.id, c.message.chat.id, tracks, title)
    await c.answer("Starting…" if ok else "Not started", show_alert=False)
    if msg:
        await c.message.answer((f"{fmt.ic('info')} " if ok else "") + msg)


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
            return await c.answer("Select at least one track first.", show_alert=True)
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
        if search and user.results_view == "list":
            await c.message.edit_text(fmt.results_text(col.title, col.tracks, page, kb.PER_PAGE), reply_markup=markup)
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
