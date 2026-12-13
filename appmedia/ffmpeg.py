"""Async ffmpeg/ffprobe helpers: probe, remux/transcode + tag, cover art, spectrogram, ZIP."""
from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path

from ..services.quality import AudioInfo, Plan

LOSSLESS = {"flac", "alac", "wavpack", "ape", "tta"}


class MediaError(Exception):
    pass


async def run(*args: str, timeout: int = 900) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except BaseException:  # timeout *or* cancellation (job cancelled): never leave ffmpeg running
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")[-1500:]


async def probe(path: Path) -> AudioInfo:
    rc, out, err = await run("ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                             str(path), timeout=60)
    if rc != 0:
        raise MediaError("Downloaded file is not valid audio.")
    data = json.loads(out or "{}")
    st = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not st:
        raise MediaError("No audio stream found.")
    codec = st.get("codec_name", "")
    lossless = codec in LOSSLESS or codec.startswith("pcm_")
    if codec.startswith("pcm_"):
        codec = "pcm"
    depth = int(st.get("bits_per_raw_sample") or st.get("bits_per_sample") or 0) or 16
    br = int(st.get("bit_rate") or data.get("format", {}).get("bit_rate") or 0) // 1000
    dur = float(data.get("format", {}).get("duration") or st.get("duration") or 0)
    if not br and dur:
        br = int(path.stat().st_size * 8 / dur / 1000)
    return AudioInfo(codec, br, int(st.get("sample_rate") or 44100), depth, dur, lossless)


async def prepare_cover(url: str, workdir: Path) -> tuple[Path | None, Path | None]:
    """Download artwork -> (embed.jpg <=1000px, thumb.jpg 320px). Failures are non-fatal."""
    if not url:
        return None, None
    from ..providers.http import client

    raw, cover, thumb = workdir / "cover.raw", workdir / "cover.jpg", workdir / "thumb.jpg"
    try:
        if url.startswith("/") or url.startswith("file:"):
            raw.write_bytes(Path(url.replace("file://", "")).read_bytes())
        else:
            r = await client().get(url)
            if r.status_code != 200 or len(r.content) > 8_000_000:
                return None, None
            raw.write_bytes(r.content)
        rc, *_ = await run("ffmpeg", "-y", "-v", "error", "-i", str(raw), "-vf",
                           "scale='min(1000,iw)':-2", "-frames:v", "1", "-q:v", "3", str(cover), timeout=60)
        rc2, *_ = await run("ffmpeg", "-y", "-v", "error", "-i", str(cover), "-vf", "scale=320:320:force_original_aspect_ratio=decrease",
                            "-frames:v", "1", "-q:v", "6", str(thumb), timeout=60)
        return (cover if rc == 0 else None), (thumb if rc2 == 0 else None)
    except Exception:  # noqa: BLE001
        return None, None


async def encode(src: Path, dst: Path, plan: Plan, tags: dict[str, str], cover: Path | None) -> None:
    """Remux (copy) or transcode according to the plan and embed tags + cover art."""
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src)]
    can_cover = cover is not None and plan.ext in ("mp3", "flac", "m4a")
    if can_cover:
        cmd += ["-i", str(cover)]
    cmd += ["-map", "0:a:0"]
    if can_cover:
        cmd += ["-map", "1:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
    cmd += ["-map_metadata", "-1"]
    if plan.action == "copy":
        cmd += ["-c:a", "copy"]
    elif plan.codec == "mp3":
        cmd += ["-c:a", "libmp3lame", "-b:a", f"{plan.bitrate}k"]
    elif plan.codec == "flac":
        cmd += ["-c:a", "flac"]
    for k, v in tags.items():
        if v:
            cmd += ["-metadata", f"{k}={v}"]
    if plan.ext == "mp3":
        cmd += ["-id3v2_version", "3", "-write_id3v1", "1"]
        if can_cover:
            cmd += ["-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
    cmd.append(str(dst))
    rc, _, err = await run(*cmd)
    if rc != 0 or not dst.exists():
        raise MediaError(f"ffmpeg failed: {err.strip()[-300:]}")


async def spectrogram(src: Path, dst: Path) -> bool:
    rc, *_ = await run("ffmpeg", "-y", "-v", "error", "-i", str(src), "-lavfi",
                       "showspectrumpic=s=1280x720:legend=1:color=intensity", str(dst), timeout=180)
    return rc == 0 and dst.exists()


async def make_zip(files: list[tuple[Path, str]], dst: Path) -> None:
    def _zip() -> None:
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED, allowZip64=True) as z:  # audio is already compressed
            for p, arc in files:
                z.write(p, arc)

    await asyncio.get_running_loop().run_in_executor(None, _zip)
