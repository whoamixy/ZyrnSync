"""Quality presets, source ranking, delivery planning and honest format reporting."""
from __future__ import annotations

from dataclasses import dataclass

from ..config import settings


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    sub: str
    bitrate: int  # target kbps for lossy presets
    lossless: bool
    bit_depth: int
    rank: int


PRESETS: dict[str, Preset] = {
    "low": Preset("low", "Low", "MP3 · 128 kbps", 128, False, 16, 0),
    "high": Preset("high", "High", "MP3 · 320 kbps", 320, False, 16, 1),
    "lossless": Preset("lossless", "Lossless", "FLAC · 16-bit", 0, True, 16, 2),
    "hifi": Preset("hifi", "Hi-Fi", "FLAC · 24-bit where available", 0, True, 24, 3),
}


def is_locked(preset_key: str, premium: bool) -> bool:
    if premium:
        return False
    free_rank = PRESETS.get(settings.free_max_quality, PRESETS["high"]).rank
    return PRESETS[preset_key].rank > free_rank


@dataclass
class DownloadOption:
    """One concrete file a provider can serve for a track."""

    url: str
    codec: str  # mp3 | flac | aac | opus | vorbis | alac | pcm
    bitrate_kbps: int = 0  # estimate, the real value is measured with ffprobe
    lossless: bool = False
    bit_depth: int = 16
    sample_rate: int = 44100
    headers: dict | None = None


@dataclass
class AudioInfo:
    codec: str
    bitrate_kbps: int
    sample_rate: int
    bit_depth: int
    duration: float
    lossless: bool

    def describe(self) -> str:
        names = {"mp3": "MP3", "flac": "FLAC", "aac": "AAC", "opus": "Opus", "vorbis": "Ogg Vorbis",
                 "alac": "ALAC"}
        n = names.get(self.codec, self.codec.upper())
        if self.lossless:
            khz = f"{self.sample_rate / 1000:g}"
            return f"{n} · {self.bit_depth}-bit/{khz} kHz"
        return f"{n} · {self.bitrate_kbps} kbps"


def rank_options(options: list[DownloadOption], preset: Preset) -> list[DownloadOption]:
    """Best-first ordering for the requested preset. The caller tries them in order."""

    def key(o: DownloadOption):
        if preset.lossless:
            depth = o.bit_depth if preset.key == "hifi" else 0
            return (0 if o.lossless else 1, -depth, -o.bitrate_kbps)
        if o.lossless or o.bitrate_kbps > preset.bitrate * 1.15:
            return (1, o.bitrate_kbps if not o.lossless else 10**6)  # needs a down-transcode
        return (0, -o.bitrate_kbps)

    return sorted(options, key=key)


@dataclass
class Plan:
    action: str  # copy | transcode
    codec: str
    ext: str
    mime: str
    bitrate: int = 0  # for lossy transcodes


CONTAINER = {  # codec -> (ext, mime)
    "mp3": ("mp3", "audio/mpeg"),
    "flac": ("flac", "audio/flac"),
    "aac": ("m4a", "audio/mp4"),
    "alac": ("m4a", "audio/mp4"),
    "opus": ("opus", "audio/ogg"),
    "vorbis": ("ogg", "audio/ogg"),
}


def plan_for(info: AudioInfo, preset: Preset) -> Plan:
    """Transcode only when needed; extension/MIME always follow the real codec."""
    if preset.lossless:
        if info.lossless:
            codec = info.codec if info.codec in ("flac", "alac") else "flac"
            ext, mime = CONTAINER[codec]
            return Plan("copy" if codec == info.codec else "transcode", codec, ext, mime)
        ext, mime = CONTAINER.get(info.codec, ("mka", "audio/x-matroska"))
        return Plan("copy", info.codec, ext, mime)  # lossy source: never fake a FLAC
    if not info.lossless and info.codec in CONTAINER and info.bitrate_kbps <= preset.bitrate * 1.15:
        ext, mime = CONTAINER[info.codec]
        return Plan("copy", info.codec, ext, mime)
    return Plan("transcode", "mp3", "mp3", "audio/mpeg", preset.bitrate)


def fallback_note(preset: Preset, delivered: AudioInfo, provider_name: str) -> str:
    if preset.lossless and not delivered.lossless:
        return (f"Requested {preset.label}, but {provider_name} offers no lossless file for this track. "
                f"Delivered {delivered.describe()}.")
    if preset.key == "hifi" and delivered.lossless and delivered.bit_depth < 24:
        return f"24-bit isn't available from {provider_name}; delivered {delivered.describe()}."
    if not preset.lossless and delivered.bitrate_kbps and delivered.bitrate_kbps < preset.bitrate * 0.85:
        return f"Source tops out at ~{delivered.bitrate_kbps} kbps (requested {preset.bitrate})."
    return ""
