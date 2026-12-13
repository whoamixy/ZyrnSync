"""Cache-first delivery: (provider, track_id, quality_fmt) -> Telegram file_id."""
from __future__ import annotations

from sqlalchemy import func, select

from ..db import session_scope
from ..models import CachedFile


async def get_cached(provider: str, track_id: str, quality_fmt: str) -> CachedFile | None:
    async with session_scope() as s:
        return (await s.execute(select(CachedFile).where(
            CachedFile.provider == provider, CachedFile.track_id == track_id,
            CachedFile.quality_fmt == quality_fmt))).scalar_one_or_none()


async def store_cached(provider: str, track_id: str, quality_fmt: str, **fields) -> None:
    async with session_scope() as s:
        row = (await s.execute(select(CachedFile).where(
            CachedFile.provider == provider, CachedFile.track_id == track_id,
            CachedFile.quality_fmt == quality_fmt))).scalar_one_or_none()
        if row is None:
            row = CachedFile(provider=provider, track_id=track_id, quality_fmt=quality_fmt, **fields)
            s.add(row)
        else:
            for k, v in fields.items():
                setattr(row, k, v)


async def drop_cached(row_id: int) -> None:
    async with session_scope() as s:
        row = await s.get(CachedFile, row_id)
        if row:
            await s.delete(row)


async def count_cached() -> int:
    async with session_scope() as s:
        return (await s.execute(select(func.count(CachedFile.id)))).scalar_one()
