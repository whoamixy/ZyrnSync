"""Jamendo (Creative Commons music, official API v3.0)."""
from __future__ import annotations

import re
from urllib.parse import urlparse

from ..config import settings
from ..services.quality import DownloadOption
from .base import Collection, LinkRef, Provider, ProviderError, Track
from .http import get_json

API = "https://api.jamendo.com/v3.0"
_FMT_RE = re.compile(r"/(mp31|mp32|ogg|flac)/?$")


class JamendoProvider(Provider):
    name = "jamendo"
    display_name = "Jamendo"
    max_quality = "lossless"
    note = "CC-licensed catalogue · FLAC when the artist allows downloads"

    def configured(self) -> bool:
        return bool(settings.jamendo_client_id)

    async def _get(self, path: str, **params):
        if not self.configured():
            raise ProviderError("Jamendo isn't configured (JAMENDO_CLIENT_ID).")
        params.update(client_id=settings.jamendo_client_id, format="json", audioformat="mp32",
                      imagesize=500)
        data = await get_json(f"{API}/{path}/", params=params)
        if data.get("headers", {}).get("status") != "success":
            raise ProviderError(data.get("headers", {}).get("error_message") or "Jamendo error.")
        return data.get("results", [])

    @staticmethod
    def _track(d: dict, album: dict | None = None) -> Track:
        album = album or {}
        return Track(
            provider="jamendo", id=str(d["id"]), title=d.get("name", "?"),
            artist=d.get("artist_name") or album.get("artist_name", ""),
            album=d.get("album_name") or album.get("name", ""),
            duration=int(d.get("duration") or 0),
            cover_url=d.get("image") or d.get("album_image") or album.get("image", ""),
            license=d.get("license_ccurl", ""), page_url=d.get("shareurl", ""),
            extra={"download": d.get("audiodownload") or "", "allowed": bool(d.get("audiodownload_allowed", True)),
                   "stream": d.get("audio") or ""})

    def parse_link(self, url: str) -> LinkRef | None:
        u = urlparse(url)
        if not (u.hostname or "").endswith("jamendo.com"):
            return None
        parts = [p for p in u.path.split("/") if p]
        for i, p in enumerate(parts[:-1]):
            if p in ("track", "album", "artist", "playlist", "list") and parts[i + 1].isdigit():
                return LinkRef("jamendo", "playlist" if p == "list" else p, parts[i + 1])
        return None

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        rows = await self._get("tracks", search=query, limit=limit, order="relevance")
        return [self._track(r) for r in rows]

    async def track(self, track_id: str) -> Track:
        rows = await self._get("tracks", id=track_id)
        if not rows:
            raise ProviderError("Track not found on Jamendo.")
        return self._track(rows[0])

    async def album(self, album_id: str) -> Collection:
        rows = await self._get("albums/tracks", id=album_id)
        if not rows:
            raise ProviderError("Album not found on Jamendo.")
        a = rows[0]
        tracks = [self._track(t, a) for t in a.get("tracks", [])]
        return Collection("jamendo", "album", str(a["id"]), a.get("name", "Album"), a.get("artist_name", ""),
                          a.get("image", ""), tracks, "Jamendo · Creative Commons licences per track")

    async def playlist(self, playlist_id: str) -> Collection:
        rows = await self._get("playlists/tracks", id=playlist_id)
        if not rows:
            raise ProviderError("Playlist not found on Jamendo.")
        p = rows[0]
        tracks = [self._track(t) for t in p.get("tracks", [])]
        return Collection("jamendo", "playlist", str(p["id"]), p.get("name", "Playlist"), p.get("user_name", ""),
                          tracks[0].cover_url if tracks else "", tracks,
                          "Jamendo · Creative Commons licences per track")

    async def discography(self, artist_id: str, limit: int = 50) -> Collection:
        rows = await self._get("artists/tracks", id=artist_id, limit=limit)
        if not rows:
            raise ProviderError("Artist not found on Jamendo.")
        a = rows[0]
        tracks = [self._track(t) for t in a.get("tracks", [])][:limit]
        return Collection("jamendo", "artist", str(a["id"]), f"{a.get('name', 'Artist')} — tracks",
                          a.get("name", ""), a.get("image", ""), tracks,
                          "Jamendo · Creative Commons licences per track")

    async def download_options(self, track: Track) -> list[DownloadOption]:
        if not track.extra.get("allowed", True) or not track.extra.get("download"):
            raise ProviderError("The artist disabled downloads for this track on Jamendo.")
        base = track.extra["download"]
        if not _FMT_RE.search(base):
            return [DownloadOption(base, "mp3", 192)]

        def v(fmt: str) -> str:
            return _FMT_RE.sub(f"/{fmt}/", base)

        # Bitrates are estimates; the delivered value is always re-measured with ffprobe.
        return [
            DownloadOption(v("flac"), "flac", 900, lossless=True, bit_depth=16, sample_rate=44100),
            DownloadOption(v("mp32"), "mp3", 192),
            DownloadOption(v("mp31"), "mp3", 96),
            DownloadOption(v("ogg"), "vorbis", 112),
        ]
