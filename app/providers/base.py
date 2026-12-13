"""Provider interface + shared data models."""
from __future__ import annotations

import abc
from dataclasses import asdict, dataclass, field
from typing import Any

from ..services.quality import DownloadOption, Preset, rank_options


class ProviderError(Exception):
    """User-presentable provider failure (not found, not available, needs config...).

    `transient=True` marks outages/timeouts/rate limits (worth retrying or failing over);
    permanent misses ("not found") leave it False and never trip a circuit breaker.
    """

    def __init__(self, message: str = "", *, transient: bool = False):
        super().__init__(message)
        self.transient = transient


@dataclass
class LinkRef:
    provider: str
    kind: str  # track | album | playlist | artist
    id: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Track:
    provider: str
    id: str
    title: str
    artist: str
    album: str = ""
    duration: int = 0
    cover_url: str = ""
    license: str = ""  # licence URL or free text, classified by services.licence
    page_url: str = ""
    isrc: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Track":
        return cls(**d)

    @property
    def display(self) -> str:
        return f"{self.artist} – {self.title}" if self.artist else self.title


@dataclass
class Collection:
    provider: str
    kind: str  # track | album | playlist | artist | search
    id: str
    title: str
    artist: str = ""
    cover_url: str = ""
    tracks: list[Track] = field(default_factory=list)
    source_note: str = ""
    unmatched: list[str] = field(default_factory=list)  # metadata items without a licensed match
    blocked: int = 0  # tracks hidden by licence policy

    @property
    def total_tracks(self) -> int:
        return len(self.tracks)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Collection":
        d = dict(d)
        d["tracks"] = [Track.from_dict(t) for t in d.get("tracks", [])]
        return cls(**d)


class Provider(abc.ABC):
    name: str = ""
    display_name: str = ""
    kind: str = "licensed"  # licensed (can deliver files) | metadata (identification only)
    operator_licensed: bool = False  # True for self-hosted/licensed catalogues the operator vouches for
    max_quality: str = "high"
    note: str = ""

    def configured(self) -> bool:
        return True

    def status(self) -> dict:
        if self.kind == "metadata":
            state = "metadata_only" if self.configured() else "needs_config"
            note = "Identifies tracks, then routes to licensed sources" if self.configured() \
                else "Limited: configure credentials for full metadata"
            if state == "needs_config" and self.name == "spotify":
                state = "metadata_only"  # oEmbed title lookup still works
        else:
            state = "available" if self.configured() else "needs_config"
            note = self.note if self.configured() else "Not configured by the operator"
        return {"name": self.name, "display_name": self.display_name, "kind": self.kind,
                "state": state, "note": note, "max_quality": self.max_quality}

    # --- interface -----------------------------------------------------
    @abc.abstractmethod
    def parse_link(self, url: str) -> LinkRef | None: ...

    @abc.abstractmethod
    async def search(self, query: str, limit: int = 10) -> list[Track]: ...

    @abc.abstractmethod
    async def track(self, track_id: str) -> Track: ...

    @abc.abstractmethod
    async def album(self, album_id: str) -> Collection: ...

    @abc.abstractmethod
    async def playlist(self, playlist_id: str) -> Collection: ...

    @abc.abstractmethod
    async def discography(self, artist_id: str, limit: int = 50) -> Collection: ...

    @abc.abstractmethod
    async def download_options(self, track: Track) -> list[DownloadOption]: ...

    async def download_url(self, track: Track, preset: Preset) -> DownloadOption:
        """Best option for the preset (what the source *actually* offers)."""
        if self.kind != "licensed":
            raise ProviderError(f"{self.display_name} is metadata-only; files come from licensed sources.")
        opts = await self.download_options(track)
        if not opts:
            raise ProviderError("No downloadable file for this track.")
        return rank_options(opts, preset)[0]

    async def resolve(self, ref: LinkRef) -> Collection:
        """Turn a parsed link into a Collection (tracks, albums, playlists, artists)."""
        if ref.kind == "track":
            t = await self.track(ref.id)
            return Collection(self.name, "track", t.id, t.title, t.artist, t.cover_url, [t])
        if ref.kind == "album":
            return await self.album(ref.id)
        if ref.kind == "playlist":
            return await self.playlist(ref.id)
        if ref.kind == "artist":
            return await self.discography(ref.id)
        raise ProviderError("Unsupported link type.")
