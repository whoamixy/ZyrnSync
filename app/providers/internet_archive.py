"""Internet Archive (public-domain / CC audio, official search + metadata APIs)."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import quote, urlparse

from ..services.quality import DownloadOption
from .base import Collection, LinkRef, Provider, ProviderError, Track
from .http import TTLCache, get_json

FORMATS: dict[str, DownloadOption] = {  # IA format label -> template option
    "24bit Flac": DownloadOption("", "flac", 1400, True, 24, 48000),
    "Flac": DownloadOption("", "flac", 900, True, 16, 44100),
    "Apple Lossless Audio": DownloadOption("", "alac", 900, True, 16, 44100),
    "WAVE": DownloadOption("", "pcm", 1411, True, 16, 44100),
    "VBR MP3": DownloadOption("", "mp3", 220),
    "MP3": DownloadOption("", "mp3", 192),
    "128Kbps MP3": DownloadOption("", "mp3", 128),
    "64Kbps MP3": DownloadOption("", "mp3", 64),
    "Ogg Vorbis": DownloadOption("", "vorbis", 160),
}
_cache = TTLCache(600)


def _first(v) -> str:
    if isinstance(v, list):
        return str(v[0]) if v else ""
    return str(v or "")


def _secs(v) -> int:
    try:
        s = str(v)
        if ":" in s:
            n = 0
            for p in s.split(":"):
                n = n * 60 + float(p)
            return int(n)
        return int(float(s))
    except (TypeError, ValueError):
        return 0


class InternetArchiveProvider(Provider):
    name = "archive"
    display_name = "Internet Archive"
    max_quality = "lossless"
    note = "Public-domain & CC audio · FLAC when the uploader provided it"

    async def _item(self, identifier: str) -> dict:
        hit = _cache.get(identifier)
        if hit:
            return hit
        data = await get_json(f"https://archive.org/metadata/{quote(identifier)}")
        if not data or "files" not in data:
            raise ProviderError("Item not found on the Internet Archive.")
        _cache.set(identifier, data)
        return data

    def _tracks(self, identifier: str, data: dict) -> list[Track]:
        meta = data.get("metadata", {})
        lic = meta.get("licenseurl", "")
        album = _first(meta.get("title"))
        creator = _first(meta.get("creator"))
        cover = f"https://archive.org/services/img/{identifier}"
        stems: dict[str, dict] = {}
        for f in data["files"]:
            if f.get("format") not in FORMATS:
                continue
            stem = f["name"].rsplit(".", 1)[0]
            cur = stems.get(stem)
            if cur is None or (f.get("source") == "original" and cur.get("source") != "original"):
                stems[stem] = f
        def order(kv):
            tn = str(kv[1].get("track", "")).split("/")[0]
            return (int(tn) if tn.isdigit() else 9999, kv[0])

        rows = sorted(stems.items(), key=order)
        return [Track("archive", f"{identifier}::{stem}", f.get("title") or stem.split("/")[-1],
                      f.get("creator") or f.get("artist") or creator, f.get("album") or album,
                      _secs(f.get("length")), cover, lic, f"https://archive.org/details/{identifier}")
                for stem, f in rows]

    def parse_link(self, url: str) -> LinkRef | None:
        u = urlparse(url)
        if (u.hostname or "").replace("www.", "") != "archive.org":
            return None
        parts = [p for p in u.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in ("details", "download"):
            return LinkRef("archive", "album", parts[1])
        return None

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        q = re.sub(r'[^\w\s]', " ", query).strip()
        if not q:
            return []
        data = await get_json("https://archive.org/advancedsearch.php", params={
            "q": f"({q}) AND mediatype:audio AND licenseurl:(http*)", "fl[]": "identifier",
            "rows": 4, "output": "json", "sort[]": "downloads desc"})
        ids = [d["identifier"] for d in data.get("response", {}).get("docs", [])]
        items = await asyncio.gather(*[self._item(i) for i in ids], return_exceptions=True)
        words = {w.lower() for w in q.split() if len(w) > 2}
        out: list[Track] = []
        for ident, item in zip(ids, items):
            if isinstance(item, Exception):
                continue
            ts = self._tracks(ident, item)
            hits = [t for t in ts if words & set(re.findall(r"\w+", (t.title + " " + t.album).lower()))]
            out.extend((hits or ts)[:3])
        return out[:limit]

    async def track(self, track_id: str) -> Track:
        ident, _, stem = track_id.partition("::")
        for t in self._tracks(ident, await self._item(ident)):
            if t.id == track_id:
                return t
        raise ProviderError("Track not found on the Internet Archive.")

    async def album(self, album_id: str) -> Collection:
        data = await self._item(album_id)
        meta = data.get("metadata", {})
        tracks = self._tracks(album_id, data)
        if not tracks:
            raise ProviderError("This Archive item contains no audio files.")
        return Collection("archive", "album", album_id, _first(meta.get("title")) or album_id,
                          _first(meta.get("creator")), f"https://archive.org/services/img/{album_id}", tracks,
                          "Internet Archive · licence taken from the item's metadata")

    async def playlist(self, playlist_id: str) -> Collection:
        return await self.album(playlist_id)

    async def discography(self, artist_id: str, limit: int = 50) -> Collection:
        data = await get_json("https://archive.org/advancedsearch.php", params={
            "q": f'creator:("{artist_id}") AND mediatype:audio', "fl[]": "identifier", "rows": 5, "output": "json"})
        ids = [d["identifier"] for d in data.get("response", {}).get("docs", [])]
        items = await asyncio.gather(*[self._item(i) for i in ids], return_exceptions=True)
        tracks: list[Track] = []
        for ident, item in zip(ids, items):
            if not isinstance(item, Exception):
                tracks.extend(self._tracks(ident, item))
        if not tracks:
            raise ProviderError("No audio found for that creator.")
        return Collection("archive", "artist", artist_id, f"{artist_id} — tracks", artist_id, tracks[0].cover_url,
                          tracks[:limit], "Internet Archive · licence per item")

    async def download_options(self, track: Track) -> list[DownloadOption]:
        ident, _, stem = track.id.partition("::")
        data = await self._item(ident)
        opts: list[DownloadOption] = []
        for f in data["files"]:
            if f["name"].rsplit(".", 1)[0] == stem and f.get("format") in FORMATS:
                t = FORMATS[f["format"]]
                opts.append(DownloadOption(f"https://archive.org/download/{ident}/{quote(f['name'], safe='/')}",
                                           t.codec, t.bitrate_kbps, t.lossless, t.bit_depth, t.sample_rate))
        return opts
