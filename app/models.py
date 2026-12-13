from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (JSON, BigInteger, Boolean, Date, DateTime, Index, Integer, String,
                        Text, UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """Naive UTC (portable across SQLite / PostgreSQL)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    username: Mapped[str | None] = mapped_column(String(64), index=True)
    first_name: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    premium_until: Mapped[datetime | None] = mapped_column(DateTime)
    usage_date: Mapped[date | None] = mapped_column(Date)
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    # --- synced settings (bot /quality + Mini App) ---
    quality: Mapped[str] = mapped_column(String(16), default="high")
    delivery: Mapped[str] = mapped_column(String(16), default="telegram")  # telegram | links
    zip_bundle: Mapped[bool] = mapped_column(Boolean, default=False)
    spectrogram: Mapped[bool] = mapped_column(Boolean, default=False)
    preview_card: Mapped[bool] = mapped_column(Boolean, default=True)
    captions: Mapped[bool] = mapped_column(Boolean, default=True)
    lang: Mapped[str] = mapped_column(String(8), default="en")
    caption_style: Mapped[str] = mapped_column(String(12), default="default")  # none|default|detailed|simple|custom
    caption_custom: Mapped[str] = mapped_column(String(400), default="")
    results_view: Mapped[str] = mapped_column(String(8), default="buttons")  # buttons | list
    provider_prefs: Mapped[dict] = mapped_column(JSON, default=dict)


class CachedFile(Base):
    """(provider, track_id, quality_fmt) -> Telegram file_id."""

    __tablename__ = "cached_files"
    __table_args__ = (UniqueConstraint("provider", "track_id", "quality_fmt", name="uq_cache_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(32))
    track_id: Mapped[str] = mapped_column(String(255))
    quality_fmt: Mapped[str] = mapped_column(String(32))
    file_id: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16), default="audio")  # audio | document
    ext: Mapped[str] = mapped_column(String(8), default="mp3")
    mime: Mapped[str] = mapped_column(String(64), default="audio/mpeg")
    info: Mapped[str] = mapped_column(String(128), default="")  # actual delivered format text
    note: Mapped[str] = mapped_column(Text, default="")  # fallback explanation
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    spec_file_id: Mapped[str | None] = mapped_column(String(255))
    archive_message_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_user_status", "user_id", "status"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued|running|done|cancelled|failed
    title: Mapped[str] = mapped_column(String(255), default="")
    total: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    progress_message_id: Mapped[int | None] = mapped_column(BigInteger)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)  # {"items": [...]}
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    charge_id: Mapped[str] = mapped_column(String(255), unique=True)
    amount: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8), default="XTR")
    days: Mapped[int] = mapped_column(Integer, default=30)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Broadcast(Base):
    __tablename__ = "broadcasts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    text: Mapped[str] = mapped_column(Text)
    premium_only: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|done|failed
    last_user_id: Mapped[int] = mapped_column(BigInteger, default=0)
    sent: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
