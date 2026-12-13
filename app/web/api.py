"""FastAPI: Mini App API (/api/me, /api/settings), admin API, Telegram webhook, static hosting."""
from __future__ import annotations

import asyncio
import hmac
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Literal

from aiogram.types import LabeledPrice, Update
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..config import settings
from ..db import engine, session_scope
from ..models import Broadcast, CachedFile, Job, User, utcnow
from ..providers.router import router as sources
from ..redis_client import get_redis
from ..runtime import runtime
from ..security import InitDataError, require_admin, verify_init_data
from ..services.quality import PRESETS, is_locked
from ..services.users import (QualityLocked, SettingsPatch, apply_settings, effective_quality, grant_premium,
                              is_premium, limits_payload, plan_payload, revoke_premium, upsert_user)
from ..worker.broadcast import run_broadcast

log = logging.getLogger("api")
STATIC = Path(__file__).parent / "static"


_bg: set[asyncio.Task] = set()


def spawn(coro) -> asyncio.Task:
    """create_task() keeps only a weak reference; hold a strong one so background work isn't GC'd mid-run."""
    t = asyncio.create_task(coro)
    _bg.add(t)
    t.add_done_callback(_bg.discard)
    return t


@asynccontextmanager
async def lifespan(_: FastAPI):
    await runtime.start(settings.role if settings.role in ("all", "web") else "web")
    yield
    await runtime.stop()


app = FastAPI(title="ZyrnSync API", lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------ public -------------------------------------
@app.get("/api/health")
async def health():
    """200 only when the database and Redis answer within 3s each; never raises."""
    checks: dict[str, str] = {}

    async def db_check():
        async with engine.connect() as c:
            await c.exec_driver_sql("SELECT 1")

    for name, fn in (("db", db_check), ("redis", lambda: get_redis().ping())):
        try:
            await asyncio.wait_for(fn(), timeout=3)
            checks[name] = "ok"
        except Exception as e:  # noqa: BLE001
            checks[name] = type(e).__name__
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse({"ok": ok, **checks}, status_code=200 if ok else 503)


@app.get("/api/public-config")
async def public_config():
    return {"operator": settings.operator_name, "dmca_email": settings.dmca_email,
            "privacy_email": settings.privacy_email, "commercial_mode": settings.commercial_mode,
            # additive, optional (older clients ignore them)
            "brand": settings.brand_name, "bot_username": settings.bot_username.lstrip("@"),
            "support_email": settings.support_email, "support_telegram": settings.support_telegram.lstrip("@")}


@app.post("/telegram/webhook")
async def webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    if not settings.use_webhook or not hmac.compare_digest(
            (x_telegram_bot_api_secret_token or "").encode(), settings.webhook_secret.encode()):
        raise HTTPException(403)
    update = Update.model_validate(await request.json(), context={"bot": runtime.bot})
    spawn(runtime.dp.feed_update(runtime.bot, update))  # ack fast, process in background
    return {"ok": True}


# ------------------------------ mini app -----------------------------------
async def current_user(authorization: str | None = Header(default=None),
                       x_telegram_init_data: str | None = Header(default=None)) -> User:
    raw = x_telegram_init_data or (authorization[4:] if authorization and authorization.lower().startswith("tma ") else "")
    try:
        data = verify_init_data(raw, settings.bot_token)
    except InitDataError as e:
        raise HTTPException(401, f"Telegram authentication failed: {e}") from e
    tg = data["user"]
    async with session_scope() as s:
        user = await upsert_user(s, int(tg["id"]), tg.get("username"),
                                 (tg.get("first_name", "") + " " + tg.get("last_name", "")).strip())
    if user.is_banned:
        raise HTTPException(403, "banned")
    return user


def me_payload(u: User) -> dict:
    prem = is_premium(u)
    return {
        "user": {"id": u.id, "name": u.first_name, "username": u.username},
        "plan": plan_payload(u),
        "settings": {"quality": effective_quality(u), "delivery": u.delivery, "zip_bundle": u.zip_bundle,
                     "spectrogram": u.spectrogram, "preview_card": u.preview_card, "captions": u.captions,
                     "lang": u.lang, "caption_style": u.caption_style, "caption_custom": u.caption_custom,
                     "results_view": u.results_view},
        "presets": [{"key": p.key, "label": p.label, "sub": p.sub, "locked": is_locked(p.key, prem)}
                    for p in PRESETS.values()],
        "providers": sources.statuses(u.provider_prefs),
        "commercial_mode": settings.commercial_mode,
        "limits": limits_payload(),
        "prices": {"currency": "XTR", "30": settings.stars_price_30d, "90": settings.stars_price_90d},
    }


@app.get("/api/me")
async def api_me(user: User = Depends(current_user)):
    return me_payload(user)


@app.post("/api/settings")
async def api_settings(patch: SettingsPatch, user: User = Depends(current_user)):
    try:
        async with session_scope() as s:
            u = await apply_settings(s, user.id, patch, set(sources.providers))
    except QualityLocked as e:
        raise HTTPException(403, str(e)) from e
    return me_payload(u)


class InvoiceReq(BaseModel):
    days: Literal[30, 90] = 30


@app.post("/api/premium/invoice")
async def api_invoice(req: InvoiceReq, user: User = Depends(current_user)):
    price = settings.stars_price_30d if req.days == 30 else settings.stars_price_90d
    link = await runtime.bot.create_invoice_link(
        title=f"{settings.brand_name} Premium · {req.days} days", description="Lossless/Hi-Fi, higher limits, priority queue.",
        payload=f"premium:{req.days}", currency="XTR", prices=[LabeledPrice(label=f"Premium {req.days}d", amount=price)],
        provider_token="")
    return {"link": link}


# ------------------------------ admin --------------------------------------
admin = [Depends(require_admin)]


def user_row(u: User) -> dict:
    return {"id": u.id, "username": u.username, "name": u.first_name, "banned": u.is_banned,
            "premium": is_premium(u), "premium_until": u.premium_until.isoformat() if u.premium_until else None,
            "created_at": u.created_at.isoformat(), "last_seen": u.last_seen.isoformat(),
            "used_today": u.usage_count if u.usage_date == utcnow().date() else 0, "quality": u.quality}


@app.get("/api/admin/stats", dependencies=admin)
async def admin_stats():
    now, day = utcnow(), utcnow() - timedelta(hours=24)
    async with session_scope() as s:
        def cnt(*where):
            return s.scalar(select(func.count(User.id)).where(*where))
        return {
            "total_users": await cnt(), "new_24h": await cnt(User.created_at >= day),
            "active_24h": await cnt(User.last_seen >= day),
            "premium_users": await cnt(User.premium_until > now), "banned_users": await cnt(User.is_banned.is_(True)),
            "cached_files": await s.scalar(select(func.count(CachedFile.id))),
            "active_jobs": await s.scalar(select(func.count(Job.id)).where(Job.status.in_(("queued", "running")))),
            "queue_length": await get_redis().zcard("q:jobs"),
        }


@app.get("/api/admin/users", dependencies=admin)
async def admin_users(q: str = "", limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0)):
    stmt = select(User).order_by(User.created_at.desc()).limit(limit).offset(max(offset, 0))
    q = q.strip().lstrip("@")
    if q:
        stmt = stmt.where(User.id == int(q)) if q.isdigit() else stmt.where(User.username.ilike(f"%{q}%"))
    async with session_scope() as s:
        return {"users": [user_row(u) for u in (await s.execute(stmt)).scalars()]}


@app.get("/api/admin/users/{uid}", dependencies=admin)
async def admin_user(uid: int):
    async with session_scope() as s:
        u = await s.get(User, uid)
        if not u:
            raise HTTPException(404, "user not found")
        return user_row(u)


class UserAction(BaseModel):
    action: Literal["ban", "unban", "grant_premium", "revoke_premium"]
    days: int = Field(default=30, ge=1, le=3650)


@app.post("/api/admin/users/{uid}", dependencies=admin)
async def admin_user_action(uid: int, body: UserAction):
    async with session_scope() as s:
        if not await s.get(User, uid):
            raise HTTPException(404, "user not found")
        if body.action in ("ban", "unban"):
            (await s.get(User, uid)).is_banned = body.action == "ban"
        elif body.action == "grant_premium":
            await grant_premium(s, uid, body.days)
        else:
            await revoke_premium(s, uid)
    async with session_scope() as s:
        return user_row(await s.get(User, uid))


class BroadcastReq(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    premium_only: bool = False


@app.post("/api/admin/broadcast", dependencies=admin)
async def admin_broadcast(body: BroadcastReq):
    async with session_scope() as s:
        b = Broadcast(text=body.text, premium_only=body.premium_only)
        s.add(b)
        await s.flush()
        bid = b.id
    spawn(run_broadcast(runtime.bot, bid))
    return {"id": bid, "status": "running"}


@app.get("/api/admin/broadcast", dependencies=admin)
async def admin_broadcasts():
    async with session_scope() as s:
        rows = (await s.execute(select(Broadcast).order_by(Broadcast.id.desc()).limit(10))).scalars()
        return {"broadcasts": [{"id": b.id, "status": b.status, "sent": b.sent, "failed": b.failed,
                                "text": b.text[:80], "created_at": b.created_at.isoformat()} for b in rows]}


# ------------------------------ static -------------------------------------
@app.get("/")
async def root():
    return RedirectResponse("/app/")


@app.get("/admin")
@app.get("/admin/")
async def admin_page():
    return FileResponse(STATIC / "admin" / "index.html")


app.mount("/app", StaticFiles(directory=STATIC / "app", html=True), name="app")
