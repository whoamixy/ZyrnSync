import asyncio

import httpx

from app.providers import http
from app.providers.base import ProviderError
from app.services import resilience
from app.services.resilience import CircuitBreaker


class Resp:
    def __init__(self, status=200, data=None, headers=None):
        self.status_code, self._d, self.headers = status, data if data is not None else {"ok": True}, headers or {}

    def json(self):
        if isinstance(self._d, Exception):
            raise self._d
        return self._d


class FakeClient:
    def __init__(self, script):
        self.script, self.calls = list(script), 0

    async def get(self, url, params=None, headers=None, **kw):
        self.calls += 1
        await asyncio.sleep(0.01)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        return item


def setup(script):
    resilience.backoff_delay = lambda *a, **k: 0.0                  # no real sleeping in tests
    http.breaker = CircuitBreaker(threshold=3, cooldown=60)
    http._host_slots.clear()
    fc = FakeClient(script)
    http.client = lambda: fc
    return fc


def run(coro):
    return asyncio.run(coro)


def test_retries_transient_5xx_then_succeeds():
    fc = setup([Resp(503), Resp(502), Resp(200, {"v": 1})])
    assert run(http.get_json("https://a.test/x")) == {"v": 1} and fc.calls == 3


def test_timeouts_and_network_errors_are_retried():
    fc = setup([httpx.TimeoutException("t"), httpx.TransportError("n"), Resp(200, {"v": 2})])
    assert run(http.get_json("https://b.test/x")) == {"v": 2} and fc.calls == 3


def test_404_is_permanent_no_retry_no_breaker():
    fc = setup([Resp(404)])
    try:
        run(http.get_json("https://c.test/x")); raise AssertionError
    except ProviderError as e:
        assert str(e) == "Not found." and not e.transient
    assert fc.calls == 1 and not http.breaker.is_open("c.test")


def test_client_error_not_retried():
    fc = setup([Resp(403)])
    try:
        run(http.get_json("https://d.test/x")); raise AssertionError
    except ProviderError as e:
        assert "403" in str(e) and not e.transient
    assert fc.calls == 1


def test_dead_host_trips_breaker_then_fails_fast():
    fc = setup([Resp(500)])
    async def main():
        for _ in range(3):
            try:
                await http.get_json("https://e.test/x", params={"n": _})
            except ProviderError as e:
                assert e.transient
        assert http.breaker.is_open("e.test")
        calls = fc.calls
        try:
            await http.get_json("https://e.test/y"); raise AssertionError
        except ProviderError as e:
            assert "temporarily unavailable" in str(e)
        assert fc.calls == calls                                      # no network call while open
        await http.get_json("https://other.test/x") if False else None
    run(main())


def test_429_retry_after_opens_breaker_for_that_long():
    setup([Resp(429, headers={"retry-after": "30"})])
    try:
        run(http.get_json("https://f.test/x")); raise AssertionError
    except ProviderError as e:
        assert "busy" in str(e)
    assert http.breaker.is_open("f.test") and 25 < http.breaker.retry_in("f.test") <= 30


def test_identical_concurrent_calls_share_one_request():
    fc = setup([Resp(200, {"v": 3})])
    async def main():
        return await asyncio.gather(*[http.get_json("https://g.test/x", params={"q": "same"}) for _ in range(8)])
    out = run(main())
    assert out == [{"v": 3}] * 8 and fc.calls == 1


def test_unreadable_body_is_transient_provider_error():
    setup([Resp(200, ValueError("bad json"))])
    try:
        run(http.get_json("https://h.test/x", retries=0)); raise AssertionError
    except ProviderError as e:
        assert e.transient
