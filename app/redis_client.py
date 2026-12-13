from __future__ import annotations

import redis.asyncio as aioredis

from .config import settings

_redis: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(
            settings.redis_url, decode_responses=True,
            socket_connect_timeout=5, socket_timeout=30, health_check_interval=30,
            retry_on_timeout=True)
    return _redis
