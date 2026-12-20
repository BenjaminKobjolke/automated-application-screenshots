"""Apple App Preview candidates: encode from a raw simulator recording, then validate.

Checked against Apple's App Preview specifications (App Store Connect Help, read
2026-12-18): portrait 886x1920 for iPhones with Dynamic Island (medium and large) and
1200x1600 for 13-inch iPads; 15-30 seconds; at most 500 MB; H.264 up to High Profile
Level 4.0 with a 10-12 Mbps target and at most 30 fps; stereo AAC 256 kbps at 44.1 or
48 kHz; .mov/.m4v/.mp4. Previews are optional for submission, and these checks do not
prove Apple will accept a file: upload acceptance stays unverified.

The encoder never stretches or upscales: it scales to cover the target and crops at most
2 % from the centre (a slightly different aspect ratio); a source that needs more is
refused. It never pads a short recording to reach the minimum, and refuses a raw file
whose frames end earlier than the script's closing still screen explains: record a longer
real interaction instead. Only the H.264 path is produced and accepted; Apple also takes
ProRes 422 HQ, which this tool neither writes nor validates.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from .compose import ffmpeg
from .ios_media_video import VideoError

# Portrait sizes per App Store screenshot slot (the same device classes).
PREVIEW_SIZES = {
    "APP_IPHONE_61": (886, 1920),
    "APP_IPHONE_67": (886, 1920),
    "APP_IPAD_PRO_3GEN_129": (1200, 1600),
}
MIN_SECONDS = 15.0
MAX_SECONDS = 30.0
MAX_BYTES = 500 * 1000 * 1000
MAX_FPS = 30
VIDEO_BITRATE = 11_000_000  # middle of Apple's 10-12 Mbps target
BITRATE_RANGE = (9_500_000, 12_500_000)  # measured over the whole file
AUDIO_BITRATE = 256_000
AUDIO_RATES = (44_100, 48_000)
H264_MAX_LEVEL = 40  # ffprobe reports level 4.0 as 40
_DURATION_SLACK = 0.05
MAX_CROP = 0.02  # at most 2 % of the picture is cropped to reach the aspect ratio
TAIL_SLACK = 1.0  # seconds of the final animation after the last scripted step


@dataclass(frozen=True)
class PreviewCheck:
    """What a file is, and every way it misses the App Preview rules."""

    facts: dict[str, object]
    issues: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """No issue was found (Apple's acceptance remains unverified)."""
        return not self.issues


def encode_app_preview(
    raw: Path, wall_seconds: float, slot: str, target: Path, still_tail: float = 0.0
) -> PreviewCheck:
    """Encode ``raw`` (variable frame rate, as simctl records) into an App Preview candidate.

    simctl writes a frame only when the display changes, so a raw file legitimately ends
    up to ``still_tail`` seconds (the script's closing wait) before the wall-clock end;
    that still screen is held. A raw that ends earlier than that lost frames, and holding
    its last frame would be padding, so it is refused.
    """
    if slot not in PREVIEW_SIZES:
        raise VideoError(f"no App Preview size for {slot}")
    if not MIN_SECONDS <= wall_seconds <= MAX_SECONDS:
        raise VideoError(
            f"the interaction lasted {wall_seconds:.1f} s; App Previews need "
            f"{MIN_SECONDS:.0f}-{MAX_SECONDS:.0f} s of real interaction (nothing is padded)"
        )
    width, height = PREVIEW_SIZES[slot]
    streams = _streams(raw)
    source = streams["video"]
    if int(source["width"]) < width or int(source["height"]) < height:
        raise VideoError(
            f"{source['width']}x{source['height']} is smaller than {width}x{height}; not upscaled"
        )
    crop = abs(int(source["width"]) / int(source["height"]) - width / height) / (width / height)
    if crop > MAX_CROP:
        raise VideoError(
            f"{source['width']}x{source['height']} would lose {crop:.0%} to cropping for "
            f"{width}x{height}; record on a simulator of the slot's device class"
        )
    recorded = float(streams["format"].get("duration") or 0)
    if recorded < wall_seconds - still_tail - TAIL_SLACK:
        raise VideoError(
            f"the recording holds {recorded:.1f} s of frames for {wall_seconds:.1f} s of "
            "interaction; frames were lost and are not padded"
        )
    picture = (
        f"tpad=stop_mode=clone:stop_duration={wall_seconds:.3f},fps={MAX_FPS},"
        f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={width}:{height},setsar=1,format=yuv420p"
    )
    rate = str(VIDEO_BITRATE)
    try:
        ffmpeg.run(
            [
                "-i", str(raw),
                "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-map", "0:v:0", "-map", "1:a:0",
                "-vf", picture,
                "-t", f"{wall_seconds:.3f}",
                "-c:v", "libx264", "-profile:v", "high", "-level:v", "4.0",
                "-b:v", rate, "-minrate", rate, "-maxrate", rate, "-bufsize", rate,
                "-x264-params", "nal-hrd=cbr:force-cfr=1",
                "-r", str(MAX_FPS),
                *_aac_arguments(), "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart",
                str(target),
            ]
        )  # fmt: skip
    except RuntimeError as error:
        raise VideoError(f"app preview encode failed: {error}") from error
    return check_app_preview(target, slot)


def check_app_preview(path: Path, slot: str) -> PreviewCheck:
    """Every way ``path`` misses the App Preview rules for ``slot`` (empty when none found)."""
    if slot not in PREVIEW_SIZES:
        return PreviewCheck({}, (f"no App Preview size for {slot}",))
    streams = _streams(path)
    video, audio, container = streams["video"], streams.get("audio"), streams["format"]
    width, height = PREVIEW_SIZES[slot]
    duration = float(container.get("duration", 0))
    size = int(container.get("size", path.stat().st_size))
    bitrate = int(video.get("bit_rate") or 0)
    rate = Fraction(str(video.get("r_frame_rate", "0/1")))
    average = Fraction(str(video.get("avg_frame_rate", "0/1")))
    facts: dict[str, Any] = {
        "container": path.suffix.lower(),
        "width": int(video["width"]),
        "height": int(video["height"]),
        "codec": video.get("codec_name"),
        "profile": video.get("profile"),
        "level": video.get("level"),
        "fps": float(rate) if rate else 0.0,
        "average_fps": round(float(average), 3) if average else 0.0,
        "video_bitrate": bitrate,
        "duration": round(duration, 3),
        "bytes": size,
        "audio": None
        if audio is None
        else {
            "codec": audio.get("codec_name"),
            "channels": audio.get("channels"),
            "sample_rate": int(audio.get("sample_rate") or 0),
            "bitrate": int(audio.get("bit_rate") or 0),
        },
    }
    issues = _layout_issues(streams["counts"], facts["container"])
    if (facts["width"], facts["height"]) != (width, height):
        issues.append(f"{facts['width']}x{facts['height']} is not {width}x{height} for {slot}")
    if facts["codec"] != "h264" or facts["profile"] not in ("High", "Main", "Constrained Baseline"):
        issues.append(f"video is {facts['codec']} {facts['profile']}, not H.264 High or lower")
    if int(video.get("level") or 99) > H264_MAX_LEVEL:
        issues.append(f"H.264 level {video.get('level')} is above 4.0")
    invalid_frame_rate = not rate or rate > MAX_FPS or abs(rate - average) > Fraction(1, 100)
    if invalid_frame_rate:
        issues.append(
            f"frame rate {facts['fps']} (average {facts['average_fps']}) is not constant <=30"
        )
    if not MIN_SECONDS - _DURATION_SLACK <= duration <= MAX_SECONDS + _DURATION_SLACK:
        issues.append(f"duration {duration:.2f} s is outside 15-30 s")
    if size > MAX_BYTES:
        issues.append(f"{size} bytes is over 500 MB")
    if not BITRATE_RANGE[0] <= bitrate <= BITRATE_RANGE[1]:
        issues.append(f"video bitrate {bitrate / 1e6:.1f} Mbps is outside the 10-12 Mbps target")
    issues += _audio_issues(facts["audio"])
    return PreviewCheck(facts, tuple(issues))


def _layout_issues(counts: dict[str, Any], container: str) -> list[str]:
    issues = []
    if counts != {"video": 1, "audio": 1}:
        issues.append(f"streams {counts}: an App Preview has one video and one audio track")
    if container not in (".mov", ".m4v", ".mp4"):
        issues.append(f"container {container} is not .mov, .m4v or .mp4")
    return issues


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


def _aac_arguments() -> list[str]:
    """AudioToolbox and Media Foundation keep the rate even for silence, ffmpeg's own
    encoder drops silence to a few kbps (then the check reports it)."""
    encoders = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, check=False
    ).stdout
    if " aac_at " in encoders:
        return ["-c:a", "aac_at", "-b:a", str(AUDIO_BITRATE), "-aac_at_mode", "cbr"]
    if " aac_mf " in encoders:
        return ["-c:a", "aac_mf", "-b:a", str(AUDIO_BITRATE)]
    return ["-c:a", "aac", "-b:a", str(AUDIO_BITRATE)]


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
        # AAC encoders report the configured rate; silence may come in a little lower.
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
        counts[kind] = counts.get(kind, 0) + 1  # timecode, data and subtitle tracks count too
        if kind in ("video", "audio") and kind not in found:
            found[kind] = stream
    found["counts"] = counts
    if "video" not in found:
        raise VideoError(f"{path.name} has no video stream")
    return found
