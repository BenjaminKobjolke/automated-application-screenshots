"""Record real iOS Simulator motion and derive a normalized preview and web variants.

``simctl io recordVideo`` writes a frame only when the display changes, so the raw file's
own duration ends at the last change (a still screen gives a one-frame file). The
recording therefore measures its wall-clock length, and the preview holds the last
frame until that length, at a constant frame rate. The raw file is kept unchanged.

The preview is H.264 (High, yuv420p) with a silent stereo AAC track, even dimensions and
faststart; it is never scaled up. Web variants are smaller H.264 files without audio. No
App Store app-preview size or length rule is checked here.
"""

from __future__ import annotations

import contextlib
import json
import os
import selectors
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .compose import ffmpeg
from .compose.video import transcode_mp4

PREVIEW_FPS = 30
# Name -> width, quality and frame rate; a preset wider than the recording is skipped.
WEB_PRESETS: dict[str, dict[str, int]] = {
    "web-720": {"width": 720, "crf": 28, "fps": 30},
    "web-480": {"width": 480, "crf": 30, "fps": 24},
}
_START_TIMEOUT_S = 20.0
_STOP_TIMEOUT_S = 60.0
_STARTED = "Recording started"

Popen = Callable[..., "subprocess.Popen[str]"]


class VideoError(RuntimeError):
    """Recording or processing failed; the raw file, if any, is kept."""


@dataclass(frozen=True)
class VideoFacts:
    """What ffprobe reports about one file."""

    duration: float
    width: int
    height: int
    video_codec: str
    audio_codec: str | None
    frame_rate: str

    def as_dict(self) -> dict[str, Any]:
        """JSON form for receipts."""
        return dict(self.__dict__)


def probe(path: Path, run: Callable[..., Any] = subprocess.run) -> VideoFacts:
    """Read duration, size and codecs with ffprobe (needs ffprobe on PATH)."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise VideoError("ffprobe is not on PATH; install ffmpeg to check videos")
    result = run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,avg_frame_rate:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode:
        raise VideoError(f"ffprobe could not read {path.name}: {result.stderr.strip()[-300:]}")
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise VideoError(f"{path.name} has no video stream")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return VideoFacts(
        duration=round(float(data.get("format", {}).get("duration", 0.0)), 3),
        width=int(video["width"]),
        height=int(video["height"]),
        video_codec=str(video["codec_name"]),
        audio_codec=str(audio["codec_name"]) if audio else None,
        frame_rate=str(video.get("avg_frame_rate", "")),
    )


class SimulatorRecording:
    """One ``simctl io recordVideo`` process; stop it with SIGINT so the file is finalized."""

    def __init__(
        self,
        udid: str,
        raw: Path,
        popen: Popen = subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._command = [
            "xcrun",
            "simctl",
            "io",
            udid,
            "recordVideo",
            "--codec=h264",
            "--force",
            str(raw),
        ]
        self._raw = raw
        self._popen = popen
        self._clock = clock
        self._process: subprocess.Popen[str] | None = None
        self._started_at = 0.0

    def start(self) -> None:
        """Start recording and wait until simctl reports it is recording."""
        self._raw.parent.mkdir(parents=True, exist_ok=True)
        process = self._popen(
            self._command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        self._process = process
        if not _wait_for_line(process, _STARTED, _START_TIMEOUT_S):
            self.abort()
            raise VideoError("simctl did not start recording")
        self._started_at = self._clock()

    def stop(self) -> float:
        """Finish the file; return the recording's wall-clock length in seconds."""
        process = self._require()
        elapsed = self._clock() - self._started_at
        process.send_signal(signal.SIGINT)
        try:
            _out, err = process.communicate(timeout=_STOP_TIMEOUT_S)
        except subprocess.TimeoutExpired as error:
            _kill(process)
            self._process = None
            raise VideoError("simctl did not finish the recording") from error
        # Cleared only once finished: an interrupt above leaves abort() able to end it.
        self._process = None
        failed = process.returncode or not self._raw.is_file() or not self._raw.stat().st_size
        if failed:
            raise VideoError(f"recording failed ({process.returncode}): {err.strip()[-300:]}")
        return round(elapsed, 3)

    def abort(self) -> None:
        """Stop a recording that is still running (on errors); never raises."""
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        process.send_signal(signal.SIGINT)
        try:
            process.communicate(timeout=_STOP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            _kill(process)

    def _require(self) -> subprocess.Popen[str]:
        if self._process is None:
            raise VideoError("no recording is running")
        return self._process


def _kill(process: subprocess.Popen[str]) -> None:
    process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=10)


def _wait_for_line(process: subprocess.Popen[str], text: str, timeout: float) -> bool:
    """Wait for ``text`` on stderr, reading the raw descriptor (no hidden buffering)."""
    if process.stderr is None:
        return False
    descriptor = process.stderr.fileno()
    seen = b""
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as selector:
        selector.register(descriptor, selectors.EVENT_READ)
        while time.monotonic() < deadline:
            if not selector.select(max(0.0, deadline - time.monotonic())):
                return False
            chunk = os.read(descriptor, 4096)
            if not chunk:
                return False
            seen = (seen + chunk)[-4096:]
            if text.encode("utf-8") in seen:
                return True
    return False


def normalize_preview(raw: Path, wall_seconds: float, output: Path) -> VideoFacts:
    """Constant-rate H.264/AAC preview of the full wall-clock length; checked after."""
    facts = probe(raw)
    pad = max(0.0, wall_seconds - facts.duration) + 1.0
    video = (
        f"[0:v]tpad=stop_mode=clone:stop_duration={pad:.3f},fps={PREVIEW_FPS},"
        "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p[v]"
    )
    _encode(
        [
            "-i",
            str(raw),
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-filter_complex",
            video,
            "-map",
            "[v]",
            "-map",
            "1:a",
            "-t",
            f"{wall_seconds:.3f}",
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-preset",
            "slow",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output),
        ]
    )
    preview = probe(output)
    problems = []
    if preview.video_codec != "h264" or preview.audio_codec != "aac":
        problems.append(f"codecs {preview.video_codec}/{preview.audio_codec}")
    odd_or_upscaled = preview.width % 2 or preview.height % 2 or preview.width > facts.width
    if odd_or_upscaled:
        problems.append(f"size {preview.width}x{preview.height}")
    if abs(preview.duration - wall_seconds) > 0.5:
        problems.append(f"duration {preview.duration}s instead of {wall_seconds}s")
    if problems:
        raise VideoError("preview check failed: " + ", ".join(problems))
    return preview


def _encode(args: list[str]) -> None:
    try:
        ffmpeg.run(args)
    except RuntimeError as error:
        raise VideoError(str(error)) from error


def web_variants(preview: Path, facts: VideoFacts, folder: Path) -> dict[str, VideoFacts]:
    """Smaller web encodes of the preview; presets wider than it are skipped (no upscaling)."""
    written = {}
    for name, settings in WEB_PRESETS.items():
        if settings["width"] >= facts.width:
            continue
        target = folder / f"{name}.mp4"
        try:
            transcode_mp4(preview, dict(settings), target)
        except RuntimeError as error:
            raise VideoError(f"{name}: {error}") from error
        written[name] = probe(target)
    return written
