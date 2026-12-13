"""Self-hosted / operator-licensed catalogue.

Put audio files in LIBRARY_DIR and describe them in LIBRARY_DIR/catalog.json:
  [{"id":"001","title":"...","artist":"...","album":"...","file":"album/01.flac",
    "cover":"album/cover.jpg","licence":"Licensed to operator (contract #123)"}]
The operator is responsible for holding the rights to everything listed here.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import settings
from ..services.quality import DownloadOption
from .base import Collection, LinkRef, Provider, ProviderError, Track


class LibraryProvider(Provider):
    name = "library"
    display_name = "Operator Library"
    operator_licensed = True
    max_quality = "hifi"
    note = "Self-hosted, operator-licensed catalogue"

    def _root(self) -> Path:
        return Path(settings.library_dir)

    def _rows(self) -> list[dict]:
        p = self._root() / "catalog.json"
        try:
            return json.loads(p.read_text("utf-8")) if p.exists() else []
        except (OSError, ValueError):
            return []

    def configured(self) -> bool:
        return bool(self._rows())

    def _t(self, r: dict) -> Track:
        cover = str((self._root() / r["cover"]).resolve()) if r.get("cover") else ""
        return Track("library", str(r["id"]), r["title"], r.get("artist", ""), r.get("album", ""),
                     int(r.get("duration", 0)), cover, r.get("licence", "Operator licensed"), "",
                     extra={"file": r["file"]})

    def parse_link(self, url: str) -> LinkRef | None:
        return None  # no public URLs; reachable through search and routing

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        words = [w for w in query.lower().split() if w]
        hits = [r for r in self._rows()
                if all(w in f"{r['title']} {r.get('artist', '')} {r.get('album', '')}".lower() for w in words)]
        return [self._t(r) for r in hits[:limit]]

    async def track(self, track_id: str) -> Track:
        for r in self._rows():
            if str(r["id"]) == track_id:
                return self._t(r)
        raise ProviderError("Track not found in the library.")

    async def album(self, album_id: str) -> Collection:
        rows = [r for r in self._rows() if r.get("album") == album_id]
        if not rows:
            raise ProviderError("Album not found in the library.")
        ts = [self._t(r) for r in rows]
        return Collection("library", "album", album_id, album_id, ts[0].artist, ts[0].cover_url, ts,
                          "Operator-licensed library")

    async def playlist(self, playlist_id: str) -> Collection:
        return await self.album(playlist_id)

    async def discography(self, artist_id: str, limit: int = 50) -> Collection:
        ts = [self._t(r) for r in self._rows() if r.get("artist") == artist_id][:limit]
        if not ts:
            raise ProviderError("Artist not found in the library.")
        return Collection("library", "artist", artist_id, f"{artist_id} — tracks", artist_id, ts[0].cover_url, ts,
                          "Operator-licensed library")

    async def download_options(self, track: Track) -> list[DownloadOption]:
        path = (self._root() / track.extra["file"]).resolve()
        if self._root().resolve() not in path.parents or not path.exists():
            raise ProviderError("File missing from the library.")
        # Real codec/bit depth are measured by ffprobe after "download" (a local copy).
        lossless = path.suffix.lower() in (".flac", ".wav", ".aiff", ".alac")
        return [DownloadOption(path.as_uri(), "flac" if lossless else "mp3", 900 if lossless else 320,
                               lossless, 24 if lossless else 16, 48000 if lossless else 44100)]
