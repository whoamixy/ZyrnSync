"""Pluggable Multi-Source Router: link parsing, search fan-out, metadata matching, licence policy."""
from __future__ import annotations

import asyncio
import logging
import re
from difflib import SequenceMatcher

from ..config import settings
from ..services.licence import classify
from ..services.resilience import CircuitBreaker
from .apple import AppleMusicProvider
from .audius import AudiusProvider
from .base import Collection, LinkRef, Provider, ProviderError, Track
from .internet_archive import InternetArchiveProvider
from .jamendo import JamendoProvider
from .library import LibraryProvider
from .spotify import SpotifyProvider

log = logging.getLogger(__name__)
URL_RE = re.compile(r"(?:https?://|spotify:)[^\s<>\"']+", re.I)
MATCH_THRESHOLD = 0.72


def _norm(s: str) -> str:
    s = re.sub(r"\(.*?\)|\[.*?\]|feat\.?.*|ft\.?.*", " ", s.lower())
    return re.sub(r"[^\w]+", " ", s).strip()


class MultiSourceRouter:
    def __init__(self, providers: list[Provider], timeout: float | None = None,
                 breaker: CircuitBreaker | None = None):
        self.providers: dict[str, Provider] = {p.name: p for p in providers}
        self.timeout = timeout if timeout is not None else settings.provider_timeout
        self.breaker = breaker or CircuitBreaker(threshold=3, cooldown=30.0, max_cooldown=300.0)

    async def call(self, p: Provider, factory):
        """Run one provider call with a hard timeout and circuit-breaker bookkeeping.
        Permanent misses ("not found") never trip the breaker; timeouts and outages do."""
        if not self.breaker.allow(p.name):
            raise ProviderError(f"{p.display_name} is cooling down after errors.", transient=True)
        try:
            r = await asyncio.wait_for(factory(), self.timeout)
        except asyncio.TimeoutError as e:
            self.breaker.failure(p.name)
            raise ProviderError(f"{p.display_name} timed out.", transient=True) from e
        except ProviderError as e:
            (self.breaker.failure if e.transient else self.breaker.success)(p.name)
            raise
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.breaker.failure(p.name)
            raise ProviderError(f"{p.display_name} failed ({type(e).__name__}).", transient=True) from e
        self.breaker.success(p.name)
        return r

    # ---------------- registry / preferences ----------------
    def get(self, name: str) -> Provider:
        try:
            return self.providers[name]
        except KeyError as e:
            raise ProviderError(f"Unknown source '{name}'.") from e

    def ordered(self, prefs: dict | None, kind: str = "licensed") -> list[Provider]:
        prefs = prefs or {}
        items = [p for p in self.providers.values() if p.kind == kind and p.configured()]
        items = [p for p in items if prefs.get(p.name, {}).get("enabled", True)]
        return sorted(items, key=lambda p: prefs.get(p.name, {}).get("priority", 50))

    def statuses(self, prefs: dict | None) -> list[dict]:
        prefs = prefs or {}
        out = []
        for i, p in enumerate(self.providers.values()):
            s = p.status()
            pr = prefs.get(p.name, {})
            s["enabled"] = pr.get("enabled", True)
            s["priority"] = pr.get("priority", 50 + i)
            s["fallback"] = ("Routes to licensed sources" if p.kind == "metadata"
                             else "Falls back to next-best format automatically")
            out.append(s)
        return sorted(out, key=lambda s: (s["kind"] != "licensed", s["priority"]))

    # ---------------- policy ----------------
    def allowed(self, t: Track) -> tuple[bool, str]:
        p = self.providers.get(t.provider)
        if p is None or p.kind != "licensed":
            return False, "not deliverable"
        if p.operator_licensed:
            return True, ""
        lic = classify(t.license)
        if settings.require_open_licence and not lic.redistributable:
            return False, lic.label
        if settings.commercial_mode and not lic.commercial_ok:
            return False, f"{lic.label} (non-commercial)"
        return True, ""

    def _filter(self, tracks: list[Track]) -> tuple[list[Track], int]:
        ok = [t for t in tracks if self.allowed(t)[0]]
        return ok, len(tracks) - len(ok)

    # ---------------- links ----------------
    @staticmethod
    def extract_urls(text: str) -> list[str]:
        return [u.rstrip(").,>") for u in URL_RE.findall(text)]

    def parse_link(self, url: str) -> tuple[Provider, LinkRef] | None:
        for p in self.providers.values():
            ref = p.parse_link(url)
            if ref:
                return p, ref
        return None

    async def resolve_link(self, url: str, prefs: dict | None = None) -> Collection:
        hit = self.parse_link(url)
        if not hit:
            raise ProviderError("Unsupported link. Supported: " +
                                ", ".join(p.display_name for p in self.providers.values() if p.parse_link))
        provider, ref = hit
        col = await provider.resolve(ref)
        if provider.kind == "metadata":
            return await self._route_metadata(col, prefs)
        col.tracks, col.blocked = self._filter(col.tracks)
        if not col.tracks:
            raise ProviderError("None of these tracks can be delivered (licence policy or no downloads allowed)."
                                if col.blocked else "Nothing playable found.")
        return col

    # ---------------- search & matching ----------------
    async def search(self, query: str, prefs: dict | None = None, limit: int = 10) -> list[Track]:
        provs = self.ordered(prefs)
        if not provs:
            raise ProviderError("No sources are enabled. Enable one in Settings.")
        # every provider has its own timeout, so one slow source can never stall the whole search
        results = await asyncio.gather(*[self.call(p, lambda p=p: p.search(query, limit)) for p in provs],
                                       return_exceptions=True)
        lists: list[list[Track]] = []
        failed = 0
        for p, r in zip(provs, results):
            if isinstance(r, BaseException):
                failed += 1
                log.warning("search failed on %s: %s", p.name, r)
                continue
            lists.append(self._filter(r)[0])
        if failed == len(provs):
            raise ProviderError("The music sources are slow or unreachable right now. Please try again in a minute.",
                                transient=True)
        merged, seen = [], set()
        for i in range(max((len(x) for x in lists), default=0)):  # interleave by priority
            for lst in lists:
                if i < len(lst):
                    t = lst[i]
                    k = (_norm(t.artist), _norm(t.title))
                    if k not in seen:
                        seen.add(k)
                        merged.append(t)
        return merged[:limit]

    @staticmethod
    def _score(want: Track, got: Track) -> float:
        if want.isrc and got.isrc and want.isrc.upper() == got.isrc.upper():
            return 1.0  # same recording
        a = SequenceMatcher(None, _norm(f"{want.artist} {want.title}"), _norm(f"{got.artist} {got.title}")).ratio()
        t = SequenceMatcher(None, _norm(want.title), _norm(got.title)).ratio()
        s = 0.5 * a + 0.5 * t if want.artist else t
        if want.duration and got.duration and abs(want.duration - got.duration) > 8:
            s -= 0.2
        return s

    async def match_track(self, meta: Track, prefs: dict | None) -> Track | None:
        found = await self.search(f"{meta.artist} {meta.title}".strip(), prefs, limit=6)
        best = max(found, key=lambda t: self._score(meta, t), default=None)
        return best if best and self._score(meta, best) >= MATCH_THRESHOLD else None

    async def find_alternatives(self, t: Track, prefs: dict | None, limit: int = 2) -> list[Track]:
        """Closest licensed copies of `t` on OTHER enabled sources (ISRC first, then title/artist/duration).
        Only tracks that pass the licence policy are returned; the original provider is skipped."""
        provs = [p for p in self.ordered(prefs) if p.name != t.provider and self.breaker.allow(p.name)]
        if not provs:
            return []
        q = f"{t.artist} {t.title}".strip()
        res = await asyncio.gather(*[self.call(p, lambda p=p: p.search(q, 6)) for p in provs], return_exceptions=True)
        scored: list[tuple[float, int, Track]] = []
        for rank, (p, r) in enumerate(zip(provs, res)):
            if isinstance(r, BaseException):
                continue
            ok = self._filter(r)[0]
            best = max(ok, key=lambda x: self._score(t, x), default=None)
            if best and self._score(t, best) >= MATCH_THRESHOLD:
                scored.append((self._score(t, best), rank, best))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [x[2] for x in scored[:limit]]

    async def _route_metadata(self, col: Collection, prefs: dict | None) -> Collection:
        sem = asyncio.Semaphore(4)

        async def one(t: Track):
            async with sem:
                try:
                    return await self.match_track(t, prefs)
                except Exception as e:  # noqa: BLE001
                    log.warning("match failed: %s", e)
                    return None

        matched = await asyncio.gather(*[one(t) for t in col.tracks[:60]])
        tracks, unmatched = [], []
        for meta, m in zip(col.tracks, matched):
            (tracks.append(m) if m else unmatched.append(meta.display))
        src = self.providers[col.provider].display_name
        out = Collection("router", col.kind, col.id, col.title, col.artist, col.cover_url, tracks,
                         f"{src} metadata → licensed/open sources · {len(tracks)} of {len(col.tracks)} matched",
                         unmatched, 0)
        if not tracks:
            raise ProviderError(f"No licensed or open-licence copy of “{col.title}” was found on the enabled "
                                f"sources, so nothing can be delivered. {src} audio is never used.")
        return out


def build_router() -> MultiSourceRouter:
    return MultiSourceRouter([JamendoProvider(), AudiusProvider(), InternetArchiveProvider(), LibraryProvider(),
                              SpotifyProvider(), AppleMusicProvider()])


router = build_router()
