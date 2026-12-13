import asyncio
import time

from app.config import settings
from app.providers.base import Collection, LinkRef, Provider, ProviderError, Track
from app.providers.router import MultiSourceRouter
from app.services.resilience import CircuitBreaker

CC_BY = "https://creativecommons.org/licenses/by/4.0/"


class Fake(Provider):
    kind = "licensed"

    def __init__(self, name, tracks=(), delay=0.0, error=None):
        self.name = self.display_name = name
        self._tracks, self._delay, self._error, self.calls = list(tracks), delay, error, 0

    def parse_link(self, url): return None
    async def track(self, i): raise ProviderError("n/a")
    async def album(self, i): raise ProviderError("n/a")
    async def playlist(self, i): raise ProviderError("n/a")
    async def discography(self, i, limit=50): raise ProviderError("n/a")
    async def download_options(self, t): return []

    async def search(self, query, limit=10):
        self.calls += 1
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error:
            raise self._error
        return self._tracks


def T(p, i, title, artist, dur=200, lic=CC_BY, isrc=""):
    return Track(p, i, title, artist, duration=dur, license=lic, isrc=isrc)


def R(*provs, timeout=0.2):
    return MultiSourceRouter(list(provs), timeout=timeout, breaker=CircuitBreaker(threshold=2, cooldown=60))


def test_slow_provider_cannot_stall_search():
    fast = Fake("fast", [T("fast", "1", "Midnight Signal", "Nova Echo")])
    slow = Fake("slow", [T("slow", "2", "x", "y")], delay=5)
    t0 = time.perf_counter()
    res = asyncio.run(R(fast, slow).search("midnight", None, 10))
    assert time.perf_counter() - t0 < 1.0 and [t.id for t in res] == ["1"]


def test_all_sources_down_is_an_honest_error_not_empty():
    r = R(Fake("a", error=ProviderError("boom", transient=True)), Fake("b", error=RuntimeError("bug")))
    try:
        asyncio.run(r.search("q", None))
        raise AssertionError("should raise")
    except ProviderError as e:
        assert e.transient and "unreachable" in str(e)


def test_empty_results_are_not_an_error():
    assert asyncio.run(R(Fake("a", []), Fake("b", [])).search("q", None)) == []


def test_breaker_skips_dead_provider_then_recovers():
    dead = Fake("dead", error=ProviderError("down", transient=True))
    ok = Fake("ok", [T("ok", "1", "Song", "Artist")])
    r = R(dead, ok)

    async def main():
        await r.search("q", None); await r.search("q", None)      # two failures trip threshold=2
        before = dead.calls
        res = await r.search("q", None)
        assert dead.calls == before and len(res) == 1              # skipped, no wasted time
        assert r.breaker.is_open("dead")

    asyncio.run(main())


def test_permanent_miss_never_trips_breaker():
    r = R(Fake("a", error=ProviderError("Not found.")), Fake("b", [T("b", "1", "S", "A")]))

    async def main():
        for _ in range(5):
            await r.search("q", None)
        assert not r.breaker.is_open("a")

    asyncio.run(main())


def test_alternatives_prefer_isrc_and_respect_policy_and_prefs():
    orig = T("audius", "9", "Midnight Signal (Original Mix)", "Nova Echo", 252, isrc="USZZ12400017")
    good = Fake("jamendo", [T("jamendo", "1", "Totally Different", "Other", 100),
                            T("jamendo", "2", "Midnight Signal", "Nova Echo", 253, isrc="USZZ12400017")])
    blocked = Fake("archive", [T("archive", "3", "Midnight Signal", "Nova Echo", 252, lic="All rights reserved")])
    weak = Fake("library", [T("library", "4", "Midnight Sign", "Nova Eco", 252)])
    self_p = Fake("audius", [T("audius", "9", "Midnight Signal", "Nova Echo")])
    r = R(good, blocked, weak, self_p)
    alts = asyncio.run(r.find_alternatives(orig, None, limit=5))
    ids = [a.id for a in alts]
    assert ids[0] == "2" and "3" not in ids and "9" not in ids      # best match first; unlicensed + same provider excluded
    assert self_p.calls == 0                                          # origin provider never queried
    alts = asyncio.run(r.find_alternatives(orig, {"jamendo": {"enabled": False}}, limit=5))
    assert "2" not in [a.id for a in alts]                            # user-disabled sources stay disabled


def test_alternatives_none_when_no_good_match():
    r = R(Fake("a", [T("a", "1", "Completely Unrelated", "Nobody")]))
    assert asyncio.run(r.find_alternatives(T("b", "7", "Midnight Signal", "Nova Echo"), None)) == []


def test_duration_mismatch_penalised():
    a = T("x", "1", "Song", "Artist", 200)
    assert MultiSourceRouter._score(a, T("y", "2", "Song", "Artist", 205)) > 0.95
    assert MultiSourceRouter._score(a, T("y", "2", "Song", "Artist", 400)) < 0.9
