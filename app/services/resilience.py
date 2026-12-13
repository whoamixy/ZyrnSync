"""Stdlib-only reliability primitives: jittered backoff, circuit breaker, single-flight, keyed locks.

Kept free of third-party imports so they can be unit-tested anywhere.
"""
from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, TypeVar

T = TypeVar("T")


def backoff_delay(attempt: int, base: float = 0.5, cap: float = 8.0,
                  rng: Callable[[], float] = random.random) -> float:
    """Full-jitter exponential backoff: uniform(0, min(cap, base * 2**attempt))."""
    return rng() * min(cap, base * (2 ** max(0, attempt)))


async def retry_async(fn: Callable[[], Awaitable[T]], *, attempts: int = 3,
                      retryable: Callable[[BaseException], bool] = lambda e: True,
                      delay_for: Callable[[BaseException, int], float | None] | None = None,
                      base: float = 0.5, cap: float = 8.0,
                      sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                      rng: Callable[[], float] = random.random) -> T:
    """Run fn(); retry transient failures with jittered exponential backoff.

    `delay_for(exc, attempt)` may return an explicit delay (e.g. a Retry-After header).
    Cancellation is never swallowed.
    """
    last: BaseException | None = None
    for attempt in range(max(1, attempts)):
        try:
            return await fn()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt + 1 >= attempts or not retryable(e):
                raise
            d = delay_for(e, attempt) if delay_for else None
            await sleep(min(cap, d) if d is not None else backoff_delay(attempt, base, cap, rng))
    raise last  # pragma: no cover


@dataclass
class _State:
    failures: int = 0
    opened_at: float | None = None  # None = closed (0.0 is a valid clock value)
    cooldown: float = 0.0
    opens: int = 0
    probing: bool = False


class CircuitBreaker:
    """closed -> (N consecutive failures) -> open -> (cooldown) -> half-open (one probe) -> closed/open."""

    def __init__(self, threshold: int = 4, cooldown: float = 20.0, max_cooldown: float = 300.0,
                 clock: Callable[[], float] = time.monotonic):
        self.threshold, self.base_cooldown, self.max_cooldown, self.clock = threshold, cooldown, max_cooldown, clock
        self._s: dict[str, _State] = {}

    def _st(self, key: str) -> _State:
        return self._s.setdefault(key, _State())

    def is_open(self, key: str) -> bool:
        """Read-only: True while calls would be rejected (does not consume the half-open probe)."""
        st = self._s.get(key)
        return bool(st and st.opened_at is not None and self.clock() - st.opened_at < st.cooldown)

    def allow(self, key: str) -> bool:
        st = self._st(key)
        if st.opened_at is None:
            return True
        if self.clock() - st.opened_at < st.cooldown:
            return False
        if st.probing:  # one probe at a time
            return False
        st.probing = True
        return True

    def retry_in(self, key: str) -> float:
        st = self._s.get(key)
        if not st or st.opened_at is None:
            return 0.0
        return max(0.0, st.cooldown - (self.clock() - st.opened_at))

    def success(self, key: str) -> None:
        self._s[key] = _State()

    def failure(self, key: str, open_for: float | None = None) -> None:
        """Record a failure. `open_for` opens immediately (e.g. honouring a 429 Retry-After)."""
        st = self._st(key)
        st.failures += 1
        if open_for is not None or st.probing or st.failures >= self.threshold:
            st.opens += 1
            st.cooldown = min(self.max_cooldown, open_for if open_for is not None
                              else self.base_cooldown * (2 ** (st.opens - 1)))
            st.opened_at, st.probing = self.clock(), False

    def snapshot(self) -> dict[str, dict]:
        return {k: {"open": self.is_open(k), "failures": s.failures, "retry_in": round(self.retry_in(k), 1)}
                for k, s in self._s.items()}


class SingleFlight:
    """Coalesce identical in-flight calls: concurrent callers share one execution."""

    def __init__(self) -> None:
        self._f: dict[Any, asyncio.Future] = {}

    async def do(self, key: Any, factory: Callable[[], Awaitable[T]]) -> T:
        fut = self._f.get(key)
        if fut is None:
            fut = asyncio.ensure_future(factory())
            self._f[key] = fut

            def _done(f: asyncio.Future, k: Any = key) -> None:
                if self._f.get(k) is f:
                    del self._f[k]
                if not f.cancelled():
                    f.exception()  # mark retrieved, avoids "never retrieved" noise

            fut.add_done_callback(_done)
        return await asyncio.shield(fut)

    def inflight(self) -> int:
        return len(self._f)


class KeyedLock:
    """Per-key asyncio lock with automatic cleanup (serialises identical work)."""

    def __init__(self) -> None:
        self._l: dict[Any, list] = {}

    @asynccontextmanager
    async def hold(self, key: Any):
        entry = self._l.setdefault(key, [asyncio.Lock(), 0])
        entry[1] += 1
        try:
            async with entry[0]:
                yield
        finally:
            entry[1] -= 1
            if entry[1] == 0:
                self._l.pop(key, None)

    def active(self) -> int:
        return len(self._l)
