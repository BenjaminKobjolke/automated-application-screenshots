"""iOS walkthrough video: recording process, normalized preview, web variants, receipt."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from ios_media_helpers import Harness, needs_posix_signals

from screenshot_tool import ios_media_video
from screenshot_tool.compose import ffmpeg
from screenshot_tool.ios_media_video import (
    SimulatorRecording,
    VideoError,
    normalize_preview,
    probe,
    web_variants,
)
from screenshot_tool.ios_media_walkthrough import Walkthrough
from screenshot_tool.ios_simulator import SimulatorInventory

needs_ffprobe = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="ffprobe not on PATH")

# Behaves like `simctl io recordVideo`: announces the start, writes the file on SIGINT.
FAKE_RECORDER = """
import signal, sys, time
target = sys.argv[1]
def finish(*_):
    open(target, "wb").write(open(sys.argv[2], "rb").read() if len(sys.argv) > 2 else b"mov")
    print("Wrote video to: " + target)
    sys.exit(0)
signal.signal(signal.SIGINT, finish)
print("Recording started", file=sys.stderr, flush=True)
while True:
    time.sleep(0.05)
"""


def still_clip(path: Path, size: str = "800x1600") -> Path:
    """A one-frame clip, like simctl's recording of a screen that never changed."""
    ffmpeg.run(
        [
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x2a6f97:s={size}:d=0.07:r=15",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return path


def _recorder(tmp_path: Path, script: str = FAKE_RECORDER, clip: Path | None = None):
    program = tmp_path / "fake_recorder.py"
    program.write_text(script, encoding="utf-8")

    def popen(command, **kwargs):
        args = [sys.executable, str(program), command[-1]] + ([str(clip)] if clip else [])
        return subprocess.Popen(args, **kwargs)

    return popen


@needs_posix_signals
def test_recording_starts_on_the_announcement_and_stops_with_sigint(tmp_path: Path):
    raw = tmp_path / "out" / "raw.mov"
    times = iter([10.0, 13.25])
    recording = SimulatorRecording("UDID", raw, _recorder(tmp_path), clock=lambda: next(times))

    recording.start()
    wall = recording.stop()

    assert wall == 3.25
    assert raw.read_bytes() == b"mov"


@needs_posix_signals
def test_start_line_after_another_line_in_the_same_write_is_seen(tmp_path: Path):
    chatty = FAKE_RECORDER.replace(
        'print("Recording started", file=sys.stderr, flush=True)',
        'sys.stderr.write("Warning: something\\nRecording started\\n"); sys.stderr.flush()',
    )
    recording = SimulatorRecording("UDID", tmp_path / "raw.mov", _recorder(tmp_path, chatty))
    recording.start()
    recording.stop()


@needs_posix_signals
def test_recording_that_never_starts_is_stopped_and_reported(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(ios_media_video, "_START_TIMEOUT_S", 0.5)
    silent = FAKE_RECORDER.replace('print("Recording started", file=sys.stderr, flush=True)', "")
    recording = SimulatorRecording("UDID", tmp_path / "raw.mov", _recorder(tmp_path, silent))

    with pytest.raises(VideoError, match="did not start"):
        recording.start()
    with pytest.raises(VideoError, match="no recording is running"):
        recording.stop()


@needs_posix_signals
def test_recording_without_a_file_is_an_error(tmp_path: Path):
    no_file = FAKE_RECORDER.replace('open(target, "wb").write', "len")
    recording = SimulatorRecording("UDID", tmp_path / "raw.mov", _recorder(tmp_path, no_file))
    recording.start()
    with pytest.raises(VideoError, match="recording failed"):
        recording.stop()


@needs_ffprobe
def test_preview_holds_a_still_recording_to_its_wall_clock_length(tmp_path: Path):
    raw = still_clip(tmp_path / "raw.mov")
    before = raw.read_bytes()

    facts = normalize_preview(raw, 3.0, tmp_path / "preview.mp4")

    assert probe(raw).duration < 0.2  # simctl's own file ends at the last change
    assert abs(facts.duration - 3.0) <= 0.1
    assert (facts.video_codec, facts.audio_codec) == ("h264", "aac")
    assert (facts.width, facts.height) == (800, 1600)
    assert facts.frame_rate == "30/1"
    assert raw.read_bytes() == before  # raw footage is kept unchanged


@needs_ffprobe
def test_web_variants_never_upscale(tmp_path: Path):
    preview_path = tmp_path / "preview.mp4"
    facts = normalize_preview(still_clip(tmp_path / "raw.mov", "600x1200"), 1.0, preview_path)

    variants = web_variants(preview_path, facts, tmp_path)

    assert set(variants) == {"web-480"}  # 720 would be wider than the 600 px recording
    assert variants["web-480"].width == 480 and variants["web-480"].audio_codec is None


@needs_ffprobe
@needs_posix_signals
def test_walkthrough_records_every_scene_and_writes_a_portable_receipt(tmp_path: Path):
    harness = Harness(tmp_path)
    clip = still_clip(tmp_path / "clip.mov")
    dwells: list[float] = []
    times = iter([0.0, 4.0])

    def recording(udid: str, raw: Path) -> SimulatorRecording:
        return SimulatorRecording(
            udid, raw, _recorder(tmp_path, clip=clip), clock=lambda: next(times)
        )

    walkthrough = Walkthrough(
        harness.profile(),
        SimulatorInventory(harness.simctl),
        harness._server,
        recording,
        sleep=dwells.append,
    )
    result = walkthrough.record(harness.out, "APP_IPHONE_61", "de-DE", 2.0)

    receipt = json.loads(result.receipt.read_text())
    assert receipt["scenes"] == ["01-home", "02-habit-edit"] and dwells == [2.0, 2.0]
    assert receipt["locale"] == "de-DE" and receipt["wall_seconds"] == 4.0
    assert set(receipt["files"]) == {"raw", "preview", "web-720", "web-480"}
    assert abs(receipt["files"]["preview"]["facts"]["duration"] - 4.0) <= 0.1
    assert receipt["owner_approval"] == "not recorded by the tool"
    assert str(tmp_path) not in result.receipt.read_text()
    assert harness.calls("launch")[-1][-4:] == ["-AppleLanguages", "(de)", "-AppleLocale", "de_DE"]
    assert harness.calls("status_bar")[-1][-1] == "clear"
