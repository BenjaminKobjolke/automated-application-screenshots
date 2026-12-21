"""Probe and validate the encoded media streams in an App Preview candidate."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .compose import ffmpeg
from .ios_media_video import VideoError

AUDIO_RATES = (44_100, 48_000)


def extract_frames(path: Path, folder: Path, poster_seconds: float) -> dict[str, str]:
    """First, middle and last frames for review, plus the suggested poster frame."""
    duration = float(_streams(path)["format"]["duration"])
    moments = {
        "first": 0.0,
        "middle": duration / 2,
        "last": max(duration - 0.05, 0.0),
        "poster": min(max(poster_seconds, 0.0), duration - 0.05),
    }
    written = {}
    for name, seconds in moments.items():
        target = folder / f"frame-{name}.png"
        try:
            ffmpeg.run(["-ss", f"{seconds:.3f}", "-i", str(path), "-frames:v", "1", str(target)])
        except RuntimeError as error:
            raise VideoError(f"frame extraction failed: {error}") from error
        written[name] = target.name
    return written

def _layout_issues(counts: dict[str, Any], container: str) -> list[str]:
    issues = []
    if counts != {"video": 1, "audio": 1}:
        issues.append(f"streams {counts}: an App Preview has one video and one audio track")
    if container not in (".mov", ".m4v", ".mp4"):
        issues.append(f"container {container} is not .mov, .m4v or .mp4")
    return issues


def _audio_issues(audio: object) -> list[str]:
    if not isinstance(audio, dict):
        return ["no audio track (Apple expects a stereo track; silence is fine)"]
    issues = []
    if audio["codec"] != "aac" or audio["channels"] != 2:
        issues.append(
            f"audio is {audio['codec']} with {audio['channels']} channel(s), not stereo AAC"
        )
    if audio["sample_rate"] not in AUDIO_RATES:
        issues.append(f"audio sample rate {audio['sample_rate']} is not 44.1 or 48 kHz")
    if audio["bitrate"] and not 200_000 <= audio["bitrate"] <= 270_000:
        issues.append(f"audio bitrate {audio['bitrate'] // 1000} kbps is not about 256 kbps")
    return issues


def _streams(path: Path) -> dict[str, dict[str, Any]]:
    if shutil.which("ffprobe") is None:
        raise VideoError("ffprobe is not on PATH; install ffmpeg")
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise VideoError(f"ffprobe could not read {path.name}: {result.stderr.strip()[-200:]}")
    data = json.loads(result.stdout)
    found: dict[str, dict[str, Any]] = {"format": data.get("format", {})}
    counts: dict[str, int] = {"video": 0, "audio": 0}
    for stream in data.get("streams", []):
        kind = str(stream.get("codec_type") or "other")
        counts[kind] = counts.get(kind, 0) + 1
        if kind in ("video", "audio") and kind not in found:
            found[kind] = stream
    found["counts"] = counts
    if "video" not in found:
        raise VideoError(f"{path.name} has no video stream")
    return found
