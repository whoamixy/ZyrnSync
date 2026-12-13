"""Async SQLAlchemy engine/session + schema bootstrap."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .config import settings

if settings.database_url.startswith("sqlite"):
    os.makedirs("data", exist_ok=True)

engine = create_async_engine(settings.database_url, pool_pre_ping=True)

if settings.database_url.startswith("sqlite"):

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=10000")
        cur.close()


SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


# Additive, idempotent column migrations for databases created by an older release.
# (table, column, DDL). create_all() never alters existing tables, so these are added here.
NEW_COLUMNS: list[tuple[str, str, str]] = [
    ("users", "caption_style", "VARCHAR(12) NOT NULL DEFAULT 'default'"),
    ("users", "caption_custom", "VARCHAR(400) NOT NULL DEFAULT ''"),
    ("users", "results_view", "VARCHAR(8) NOT NULL DEFAULT 'buttons'"),
]
# Run once, right after caption_style is added: users who had captions switched off keep that choice.
POST_ADD = {"caption_style": "UPDATE users SET caption_style = 'none' WHERE captions = FALSE"}


def migrate_sync(conn) -> list[str]:
    from sqlalchemy import inspect

    insp = inspect(conn)
    added = []
    for table, col, ddl in NEW_COLUMNS:
        if not insp.has_table(table) or col in {c["name"] for c in insp.get_columns(table)}:
            continue
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        if col in POST_ADD:
            conn.exec_driver_sql(POST_ADD[col])
        added.append(f"{table}.{col}")
    return added


async def init_db() -> None:
    """Create tables (idempotent) and apply additive column migrations. For bigger schema changes add
    Alembic on top of models.Base."""
    from .models import Base

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(migrate_sync)
