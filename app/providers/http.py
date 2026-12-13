"""Shared keep-alive HTTP client, resilient JSON GET (retries + jitter + per-host circuit breaker), TTL cache."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from ..config import settings
from ..services.resilience import CircuitBreaker, SingleFlight, retry_async
from .base import ProviderError

UA = f"{settings.brand_name}/1.0 (+licensed-and-open-sources-only)"
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_RETRY_AFTER = 3.0  # never make a user wait longer than this inside one request; fail over instead
_client: httpx.AsyncClient | None = None
breaker = CircuitBreaker(threshold=4, cooldown=20.0, max_cooldown=300.0)  # keyed by host
_flight = SingleFlight()
_host_slots: dict[str, asyncio.Semaphore] = {}
PER_HOST_CONCURRENCY = 8


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=6.0), follow_redirects=True, headers={"User-Agent": UA},
            limits=httpx.Limits(max_connections=60, max_keepalive_connections=30, keepalive_expiry=30.0))
    return _client


async def aclose() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


class _Retryable(Exception):
    def __init__(self, status: int, retry_after: float | None = None):
        super().__init__(f"HTTP {status}")
        self.status, self.retry_after = status, retry_after


def _is_transient(e: BaseException) -> bool:
    if isinstance(e, _Retryable):  # a long Retry-After means "go away for a while": fail fast + open the breaker
        return e.retry_after is None or e.retry_after <= MAX_RETRY_AFTER
    return isinstance(e, (httpx.TransportError, httpx.TimeoutException))


def _retry_after(r: Any) -> float | None:
    try:
        return max(0.0, float(r.headers.get("retry-after", "")))
    except (TypeError, ValueError):
        return None


async def get_json(url: str, params: dict | None = None, headers: dict | None = None,
                   retries: int = 2, timeout: float | None = None) -> Any:
    """GET -> JSON. Identical concurrent calls are coalesced; transient failures are retried with
    full-jitter backoff; a host that keeps failing is paused (circuit open) so users get a fast,
    honest error instead of a stall."""
    key = (url, json.dumps(params, sort_keys=True, default=str), json.dumps(headers, sort_keys=True, default=str))
    return await _flight.do(key, lambda: _get_json(url, params, headers, retries, timeout))


async def _get_json(url: str, params: dict | None, headers: dict | None, retries: int, timeout: float | None) -> Any:
    host = urlparse(url).hostname or url
    if not breaker.allow(host):
        raise ProviderError(f"{host} is temporarily unavailable; retrying shortly.", transient=True)
    sem = _host_slots.setdefault(host, asyncio.Semaphore(PER_HOST_CONCURRENCY))

    async def once() -> Any:
        async with sem:
            kw = {"timeout": timeout} if timeout else {}
            r = await client().get(url, params=params, headers=headers, **kw)
        if r.status_code == 404:
            raise ProviderError("Not found.")
        if r.status_code in RETRY_STATUS:
            raise _Retryable(r.status_code, _retry_after(r))
        if r.status_code >= 400:
            raise ProviderError(f"Source rejected the request (HTTP {r.status_code}).")
        try:
            return r.json()
        except ValueError as e:
            raise ProviderError("Source returned an unreadable response.", transient=True) from e

    try:
        data = await retry_async(
            once, attempts=retries + 1, retryable=_is_transient,
            delay_for=lambda e, _a: min(MAX_RETRY_AFTER, e.retry_after) if isinstance(e, _Retryable) and e.retry_after else None)
    except ProviderError as e:
        if e.transient:
            breaker.failure(host)
        raise
    except _Retryable as e:
        breaker.failure(host, open_for=min(60.0, e.retry_after) if e.status == 429 and e.retry_after else None)
        raise ProviderError(f"Source is busy right now (HTTP {e.status}).", transient=True) from e
    except (httpx.TransportError, httpx.TimeoutException) as e:
        breaker.failure(host)
        raise ProviderError(f"Source temporarily unavailable ({type(e).__name__}).", transient=True) from e
    breaker.success(host)
    return data


class TTLCache:
    def __init__(self, ttl: float = 600, maxsize: int = 256):
        self.ttl, self.maxsize, self._d = ttl, maxsize, {}

    def get(self, k):
        v = self._d.get(k)
        if v and v[0] > time.time():
            return v[1]
        self._d.pop(k, None)
        return None

    def set(self, k, val):
        if len(self._d) >= self.maxsize:
            self._d.pop(next(iter(self._d)))
        self._d[k] = (time.time() + self.ttl, val)
