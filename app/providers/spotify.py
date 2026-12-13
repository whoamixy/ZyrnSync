"""Spotify — METADATA ONLY (official Web API / oEmbed). Never downloads or decrypts audio.

Used to identify what a shared link refers to; the router then looks for a licensed
or open-licence copy on the real sources and honestly reports when none exists.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlparse

from ..config import settings
from ..services.quality import DownloadOption
from .base import Collection, LinkRef, Provider, ProviderError, Track
from .http import client, get_json

_URI = re.compile(r"^spotify:(track|album|playlist|artist):(\w+)$")


class SpotifyProvider(Provider):
    name = "spotify"
    display_name = "Spotify"
    kind = "metadata"
    note = "Metadata routing only"
    _tok: tuple[str, float] | None = None

    def configured(self) -> bool:
        return bool(settings.spotify_client_id and settings.spotify_client_secret)

    async def _token(self) -> str:
        if self._tok and self._tok[1] > time.time() + 30:
            return self._tok[0]
        r = await client().post("https://accounts.spotify.com/api/token", data={"grant_type": "client_credentials"},
                                auth=(settings.spotify_client_id, settings.spotify_client_secret))
        if r.status_code != 200:
            raise ProviderError("Spotify credentials were rejected.")
        j = r.json()
        SpotifyProvider._tok = (j["access_token"], time.time() + j["expires_in"])
        return j["access_token"]

    async def _api(self, path: str, **params):
        tok = await self._token()
        return await get_json(f"https://api.spotify.com/v1{path}", params=params,
                              headers={"Authorization": f"Bearer {tok}"})

    def parse_link(self, url: str) -> LinkRef | None:
        if m := _URI.match(url.strip()):
            return LinkRef("spotify", m.group(1), m.group(2))
        u = urlparse(url)
        if (u.hostname or "") != "open.spotify.com":
            return None
        parts = [p for p in u.path.split("/") if p and not p.startswith("intl-")]
        if len(parts) >= 2 and parts[0] in ("track", "album", "playlist", "artist"):
            return LinkRef("spotify", parts[0], parts[1], {"url": f"https://open.spotify.com/{parts[0]}/{parts[1]}"})
        return None

    @staticmethod
    def _t(d: dict, album: dict | None = None) -> Track:
        alb = d.get("album") or album or {}
        imgs = alb.get("images") or []
        return Track("spotify", d["id"], d["name"], ", ".join(a["name"] for a in d.get("artists", [])[:2]),
                     alb.get("name", ""), int((d.get("duration_ms") or 0) / 1000), imgs[0]["url"] if imgs else "",
                     "", d.get("external_urls", {}).get("spotify", ""),
                     (d.get("external_ids") or {}).get("isrc", ""))

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        if not self.configured():
            return []
        d = await self._api("/search", q=query, type="track", limit=limit)
        return [self._t(t) for t in d["tracks"]["items"]]

    async def _oembed(self, ref_url: str) -> dict:
        return await get_json("https://open.spotify.com/oembed", params={"url": ref_url})

    async def track(self, track_id: str) -> Track:
        if self.configured():
            return self._t(await self._api(f"/tracks/{track_id}"))
        j = await self._oembed(f"https://open.spotify.com/track/{track_id}")
        return Track("spotify", track_id, j.get("title", "?"), "", "", 0, j.get("thumbnail_url", ""))

    async def album(self, album_id: str) -> Collection:
        if not self.configured():
            raise ProviderError("Album links need SPOTIFY_CLIENT_ID/SECRET on this bot. Try a track link or search.")
        a = await self._api(f"/albums/{album_id}")
        ts = [self._t(t, a) for t in a["tracks"]["items"]]
        return Collection("spotify", "album", album_id, a["name"], ", ".join(x["name"] for x in a["artists"][:2]),
                          (a.get("images") or [{}])[0].get("url", ""), ts, "Metadata from Spotify")

    async def playlist(self, playlist_id: str) -> Collection:
        if not self.configured():
            raise ProviderError("Playlist links need SPOTIFY_CLIENT_ID/SECRET on this bot.")
        p = await self._api(f"/playlists/{playlist_id}")
        ts = [self._t(i["track"]) for i in p["tracks"]["items"] if i.get("track") and i["track"].get("id")]
        return Collection("spotify", "playlist", playlist_id, p["name"], (p.get("owner") or {}).get("display_name", ""),
                          (p.get("images") or [{}])[0].get("url", ""), ts, "Metadata from Spotify")

    async def discography(self, artist_id: str, limit: int = 50) -> Collection:
        if not self.configured():
            raise ProviderError("Artist links need SPOTIFY_CLIENT_ID/SECRET on this bot.")
        a = await self._api(f"/artists/{artist_id}")
        top = await self._api(f"/artists/{artist_id}/top-tracks", market="US")
        ts = [self._t(t) for t in top["tracks"]][:limit]
        return Collection("spotify", "artist", artist_id, f"{a['name']} — top tracks", a["name"],
                          (a.get("images") or [{}])[0].get("url", ""), ts, "Metadata from Spotify")

    async def download_options(self, track: Track) -> list[DownloadOption]:
        raise ProviderError("Spotify is metadata-only. Audio is never taken from Spotify.")
