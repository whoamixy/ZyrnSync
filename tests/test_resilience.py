import asyncio

from app.services.resilience import CircuitBreaker, KeyedLock, SingleFlight, backoff_delay, retry_async


def test_backoff_is_exponential_capped_and_jittered():
    assert backoff_delay(0, 0.5, 8, rng=lambda: 1.0) == 0.5
    assert backoff_delay(3, 0.5, 8, rng=lambda: 1.0) == 4.0
    assert backoff_delay(10, 0.5, 8, rng=lambda: 1.0) == 8.0  # capped
    assert backoff_delay(3, 0.5, 8, rng=lambda: 0.0) == 0.0   # full jitter lower bound
    vals = {backoff_delay(4) for _ in range(20)}
    assert len(vals) > 5 and all(0 <= v <= 8 for v in vals)


def test_retry_succeeds_after_transient_failures():
    calls, slept = [], []

    async def fn():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("boom")
        return "ok"

    async def sleep(d):
        slept.append(d)

    assert asyncio.run(retry_async(fn, attempts=3, retryable=lambda e: True, sleep=sleep, rng=lambda: 1.0)) == "ok"
    assert len(calls) == 3 and slept == [0.5, 1.0]


def test_retry_gives_up_and_skips_non_retryable():
    n = []

    async def bad():
        n.append(1)
        raise ValueError("permanent")

    async def nosleep(_):
        pass

    for retryable, expect in ((lambda e: False, 1), (lambda e: True, 3)):
        n.clear()
        try:
            asyncio.run(retry_async(bad, attempts=3, retryable=retryable, sleep=nosleep))
            raise AssertionError("should raise")
        except ValueError:
            pass
        assert len(n) == expect


def test_retry_honours_explicit_delay_and_cap():
    slept = []

    async def sleep(d):
        slept.append(d)

    async def fn():
        raise OSError

    try:
        asyncio.run(retry_async(fn, attempts=2, delay_for=lambda e, a: 99.0, cap=5.0, sleep=sleep))
    except OSError:
        pass
    assert slept == [5.0]


def test_circuit_breaker_lifecycle():
    t = [0.0]
    cb = CircuitBreaker(threshold=3, cooldown=10, max_cooldown=100, clock=lambda: t[0])
    assert cb.allow("h")
    cb.failure("h"); cb.failure("h")
    assert cb.allow("h") and not cb.is_open("h")
    cb.failure("h")                       # third failure opens it
    assert cb.is_open("h") and not cb.allow("h") and 9 < cb.retry_in("h") <= 10
    t[0] = 11                             # cooldown over: exactly ONE probe
    assert cb.allow("h") and not cb.allow("h")
    cb.failure("h")                       # probe fails -> reopens with doubled cooldown
    assert cb.is_open("h") and cb.retry_in("h") > 19
    t[0] += 21
    assert cb.allow("h")
    cb.success("h")                       # probe succeeds -> closed again
    assert not cb.is_open("h") and cb.allow("h") and cb.snapshot()["h"]["failures"] == 0


def test_circuit_breaker_open_for_and_isolation():
    t = [0.0]
    cb = CircuitBreaker(threshold=5, clock=lambda: t[0])
    cb.failure("a", open_for=30)          # e.g. 429 Retry-After
    assert cb.is_open("a") and cb.allow("b")
    t[0] = 31
    assert cb.allow("a")


def test_single_flight_coalesces_and_propagates_errors():
    sf, runs = SingleFlight(), []

    async def work():
        runs.append(1)
        await asyncio.sleep(0.05)
        return 42

    async def boom():
        runs.append(1)
        await asyncio.sleep(0.02)
        raise RuntimeError("x")

    async def main():
        r = await asyncio.gather(*[sf.do("k", work) for _ in range(10)])
        assert r == [42] * 10 and len(runs) == 1 and sf.inflight() == 0
        runs.clear()
        res = await asyncio.gather(*[sf.do("e", boom) for _ in range(3)], return_exceptions=True)
        assert all(isinstance(x, RuntimeError) for x in res) and len(runs) == 1
        assert await sf.do("k", work) == 42 and len(runs) == 2  # a new call after completion runs again

    asyncio.run(main())


def test_keyed_lock_serialises_same_key_only():
    kl, order = KeyedLock(), []

    async def job(key, tag):
        async with kl.hold(key):
            order.append(f"{tag}+")
            await asyncio.sleep(0.03)
            order.append(f"{tag}-")

    async def main():
        await asyncio.gather(job("k", "a"), job("k", "b"), job("z", "c"))
        assert kl.active() == 0
        ia, ib = order.index("a+"), order.index("b+")
        first, second = ("a", "b") if ia < ib else ("b", "a")
        assert order.index(f"{first}-") < order.index(f"{second}+")   # same key never overlaps
        assert order.index("c+") < order.index("a-") or order.index("c+") < order.index("b-")  # other key runs in parallel

    asyncio.run(main())
