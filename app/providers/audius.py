"""Audius (open music network, public REST API)."""
from __future__ import annotations

from urllib.parse import urlparse

from ..config import settings
from ..services.quality import DownloadOption
from .base import Collection, LinkRef, Provider, ProviderError, Track
from .http import get_json

API = "https://api.audius.co/v1"
RESERVED = {"explore", "feed", "trending", "library", "upload", "settings", "about", "terms", "signup"}


class AudiusProvider(Provider):
    name = "audius"
    display_name = "Audius"
    max_quality = "high"
    note = "Streams are MP3; only tracks with open licences are delivered"

    async def _get(self, path: str, **params):
        params["app_name"] = settings.audius_app_name
        data = await get_json(f"{API}{path}", params=params)
        return data.get("data")

    def _track(self, d: dict) -> Track:
        art = d.get("artwork") or {}
        return Track(
            provider="audius", id=str(d["id"]), title=d.get("title", "?"),
            artist=(d.get("user") or {}).get("name", ""), album="",
            duration=int(d.get("duration") or 0),
            cover_url=art.get("480x480") or art.get("1000x1000") or art.get("150x150") or "",
            license=d.get("license") or "",
            page_url="https://audius.co" + d["permalink"] if d.get("permalink") else "",
            extra={"downloadable": bool(d.get("is_downloadable"))})

    def parse_link(self, url: str) -> LinkRef | None:
        u = urlparse(url)
        if (u.hostname or "").replace("www.", "") != "audius.co":
            return None
        parts = [p for p in u.path.split("/") if p]
        if not parts or parts[0] in RESERVED:
            return None
        clean = f"https://audius.co{u.path}"
        if len(parts) == 1:
            return LinkRef("audius", "artist", clean)
        if len(parts) >= 3 and parts[1] in ("album", "playlist"):
            return LinkRef("audius", parts[1] if parts[1] == "album" else "playlist", clean)
        if len(parts) == 2 and parts[1] not in ("tracks", "albums", "playlists", "reposts", "followers"):
            return LinkRef("audius", "track", clean)
        return LinkRef("audius", "artist", f"https://audius.co/{parts[0]}")

    async def _resolve(self, url_or_id: str):
        if url_or_id.startswith("http"):
            data = await self._get("/resolve", url=url_or_id)
            if not data:
                raise ProviderError("Not found on Audius.")
            return data
        return None

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        rows = await self._get("/tracks/search", query=query, limit=limit) or []
        return [self._track(r) for r in rows]

    async def track(self, track_id: str) -> Track:
        data = await self._resolve(track_id)
        if data is None:
            data = await self._get(f"/tracks/{track_id}")
        if not data:
            raise ProviderError("Track not found on Audius.")
        return self._track(data)

    async def _playlist(self, pid: str, kind: str) -> Collection:
        data = await self._resolve(pid)
        if isinstance(data, list):
            data = data[0] if data else None
        if data is None:
            rows = await self._get(f"/playlists/{pid}")
            data = rows[0] if rows else None
        if not data:
            raise ProviderError("Playlist not found on Audius.")
        raw = data.get("tracks")
        if raw is None:
            raw = await self._get(f"/playlists/{data['id']}/tracks") or []
        tracks = [self._track(t) for t in raw]
        art = data.get("artwork") or {}
        return Collection("audius", "album" if data.get("is_album") else kind, str(data["id"]),
                          data.get("playlist_name", "Playlist"), (data.get("user") or {}).get("name", ""),
                          art.get("480x480") or art.get("1000x1000") or "", tracks,
                          "Audius · licence per track")

    async def album(self, album_id: str) -> Collection:
        return await self._playlist(album_id, "album")

    async def playlist(self, playlist_id: str) -> Collection:
        return await self._playlist(playlist_id, "playlist")

    async def discography(self, artist_id: str, limit: int = 50) -> Collection:
        user = await self._resolve(artist_id)
        if user is None:
            user = await self._get(f"/users/{artist_id}")
        if isinstance(user, list):
            user = user[0] if user else None
        if not user:
            raise ProviderError("Artist not found on Audius.")
        rows = await self._get(f"/users/{user['id']}/tracks", limit=limit, sort="date") or []
        pic = user.get("profile_picture") or {}
        return Collection("audius", "artist", str(user["id"]), f"{user.get('name', 'Artist')} — tracks",
                          user.get("name", ""), pic.get("480x480") or pic.get("150x150") or "",
                          [self._track(t) for t in rows], "Audius · licence per track")

    async def download_options(self, track: Track) -> list[DownloadOption]:
        url = f"{API}/tracks/{track.id}/stream?app_name={settings.audius_app_name}"
        return [DownloadOption(url, "mp3", 320)]
