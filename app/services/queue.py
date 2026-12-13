"""Redis-backed priority queue, cancellation flags and short-lived keyed blobs.

Layout
  q:jobs            ZSET  job_id -> priority*1e11 + enqueue time   (premium first, FIFO inside tier)
  cancel:{job}      STR   set when the user presses Cancel (TTL 1 day)
  blob:{key}        STR   JSON (search results, collection cards), short hashed key (TTL 2h)
  sel:{key}         SET   selected track indexes for the interactive picker
Durable job state lives in the DB (`jobs` table) so a restart can re-enqueue unfinished work.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from ..redis_client import get_redis

QUEUE = "q:jobs"
BLOB_TTL = 2 * 3600


async def enqueue(job_id: str, priority: int) -> None:
    await get_redis().zadd(QUEUE, {job_id: priority * 1e11 + time.time()})


async def pop_job(timeout: int = 5) -> str | None:
    res = await get_redis().bzpopmin(QUEUE, timeout=timeout)
    return res[1] if res else None


async def remove_from_queue(job_id: str) -> bool:
    return bool(await get_redis().zrem(QUEUE, job_id))


async def queued_ids() -> set[str]:
    return set(await get_redis().zrange(QUEUE, 0, -1))


async def request_cancel(job_id: str) -> None:
    await get_redis().set(f"cancel:{job_id}", "1", ex=86400)


async def is_cancelled(job_id: str) -> bool:
    return bool(await get_redis().exists(f"cancel:{job_id}"))


async def put_blob(data: dict | list, ttl: int = BLOB_TTL) -> str:
    """Store data under a short hashed key so callback_data stays far below 64 bytes."""
    raw = json.dumps(data, ensure_ascii=False)
    key = hashlib.sha1(raw.encode() + os.urandom(8)).hexdigest()[:10]
    await get_redis().set(f"blob:{key}", raw, ex=ttl)
    return key


async def get_blob(key: str):
    raw = await get_redis().get(f"blob:{key}")
    return json.loads(raw) if raw else None


async def toggle_selected(key: str, idx: int) -> set[int]:
    r = get_redis()
    k = f"sel:{key}"
    if await r.sismember(k, str(idx)):
        await r.srem(k, str(idx))
    else:
        await r.sadd(k, str(idx))
    await r.expire(k, BLOB_TTL)
    return await get_selected(key)


async def set_selected(key: str, idxs: set[int]) -> None:
    r = get_redis()
    k = f"sel:{key}"
    await r.delete(k)
    if idxs:
        await r.sadd(k, *[str(i) for i in idxs])
        await r.expire(k, BLOB_TTL)


async def get_selected(key: str) -> set[int]:
    return {int(x) for x in await get_redis().smembers(f"sel:{key}")}


async def rate_limit(user_id: int, ms: int = 700) -> bool:
    """True if allowed (simple per-user flood guard)."""
    return bool(await get_redis().set(f"rl:{user_id}", "1", nx=True, px=ms))
