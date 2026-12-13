"""Apple Music — METADATA ONLY via the public iTunes lookup API. No audio is fetched from Apple."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from ..config import settings
from ..services.quality import DownloadOption
from .base import Collection, LinkRef, Provider, ProviderError, Track
from .http import get_json

LOOKUP = "https://itunes.apple.com/lookup"
SEARCH = "https://itunes.apple.com/search"


class AppleMusicProvider(Provider):
    name = "apple"
    display_name = "Apple Music"
    kind = "metadata"
    note = "Metadata routing only"

    @staticmethod
    def _art(d: dict) -> str:
        return re.sub(r"\d+x\d+bb", "600x600bb", d.get("artworkUrl100", ""))

    def _t(self, d: dict) -> Track:
        return Track("apple", str(d["trackId"]), d.get("trackName", "?"), d.get("artistName", ""),
                     d.get("collectionName", ""), int((d.get("trackTimeMillis") or 0) / 1000), self._art(d),
                     "", d.get("trackViewUrl", ""))

    def parse_link(self, url: str) -> LinkRef | None:
        u = urlparse(url)
        if (u.hostname or "") not in ("music.apple.com", "itunes.apple.com"):
            return None
        parts = [p for p in u.path.split("/") if p]
        cc = parts[0] if parts and len(parts[0]) == 2 else settings.apple_storefront
        if "album" in parts:
            tid = parse_qs(u.query).get("i", [""])[0]
            if tid.isdigit():
                return LinkRef("apple", "track", tid, {"cc": cc})
            return LinkRef("apple", "album", parts[-1], {"cc": cc})
        if "song" in parts:
            return LinkRef("apple", "track", parts[-1], {"cc": cc})
        if "artist" in parts:
            return LinkRef("apple", "artist", parts[-1], {"cc": cc})
        if "playlist" in parts:
            return LinkRef("apple", "playlist", parts[-1], {"cc": cc})
        return None

    async def _lookup(self, **params) -> list[dict]:
        params.setdefault("country", settings.apple_storefront)
        return (await get_json(LOOKUP, params=params)).get("results", [])

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        d = await get_json(SEARCH, params={"term": query, "entity": "song", "limit": limit,
                                           "country": settings.apple_storefront})
        return [self._t(r) for r in d.get("results", []) if r.get("trackId")]

    async def track(self, track_id: str) -> Track:
        rows = [r for r in await self._lookup(id=track_id) if r.get("trackId")]
        if not rows:
            raise ProviderError("Track not found on Apple Music.")
        return self._t(rows[0])

    async def album(self, album_id: str) -> Collection:
        rows = await self._lookup(id=album_id, entity="song")
        head = next((r for r in rows if r.get("wrapperType") == "collection"), None)
        if not head:
            raise ProviderError("Album not found on Apple Music.")
        ts = [self._t(r) for r in rows if r.get("wrapperType") == "track"]
        return Collection("apple", "album", album_id, head.get("collectionName", "Album"), head.get("artistName", ""),
                          self._art(head), ts, "Metadata from Apple Music")

    async def playlist(self, playlist_id: str) -> Collection:
        raise ProviderError("Apple Music playlists aren't exposed by Apple's public API. "
                            "Send an album/track link or search by name instead.")

    async def discography(self, artist_id: str, limit: int = 50) -> Collection:
        rows = await self._lookup(id=artist_id, entity="song", limit=limit)
        head = next((r for r in rows if r.get("wrapperType") == "artist"), None)
        if not head:
            raise ProviderError("Artist not found on Apple Music.")
        ts = [self._t(r) for r in rows if r.get("wrapperType") == "track"]
        return Collection("apple", "artist", artist_id, f"{head['artistName']} — top songs", head["artistName"],
                          ts[0].cover_url if ts else "", ts, "Metadata from Apple Music")

    async def download_options(self, track: Track) -> list[DownloadOption]:
        raise ProviderError("Apple Music is metadata-only. Audio is never taken from Apple.")
