"""Apple App Preview path: script parsing, encoding, validation and the recorder."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from ios_media_helpers import Harness, needs_posix_signals, profile_data
from test_ios_media_video import _recorder

from screenshot_tool import ios_media_cli
from screenshot_tool.compose import ffmpeg
from screenshot_tool.ios_media_app_preview import (
    PreviewCheck,
    _aac_arguments,
    check_app_preview,
    encode_app_preview,
)
from screenshot_tool.ios_media_preview_recorder import AppPreviewRecorder
from screenshot_tool.ios_media_profile_fields import ProfileError
from screenshot_tool.ios_media_video import SimulatorRecording, VideoError
from screenshot_tool.ios_simulator import SimulatorInventory
from screenshot_tool.live_types import LiveError

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe are a documented host requirement"
)

SCRIPT = {
    "start": "home",
    "poster_seconds": 5,
    "steps": [
        {"do": "wait", "seconds": 2},
        {
            "do": "tap_text",
            "text": {"en-US": "Morning walk", "de-DE": "Morgenspaziergang"},
            "expect": {"en-US": ["Change status"], "de-DE": ["Status ändern"]},
        },
        {
            "do": "tap_text",
            "text": {"en-US": "Back", "de-DE": "Zurück"},
            "expect": {"en-US": ["Morning walk"], "de-DE": ["Morgenspaziergang"]},
        },
    ],
}


def moving_clip(path: Path, size: str, seconds: float = 16.0, rate: int = 4) -> Path:
    """A raw recording; few frames per second, like simctl's change-driven recording."""
    ffmpeg.run(
        ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}"]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    )
    return path


def _unexpected(check: PreviewCheck) -> list[str]:
    """Issues, minus the silence bitrate that only AudioToolbox (macOS) can hold."""
    if "aac_at" in _aac_arguments():
        return list(check.issues)
    return [issue for issue in check.issues if not issue.startswith("audio bitrate ")]


def test_script_needs_real_interaction_and_every_locale(tmp_path: Path):
    only_waits = {"start": "home", "steps": [{"do": "wait", "seconds": 20}]}
    for script, message in (
        (only_waits, "real interaction"),
        ({**SCRIPT, "steps": [{"do": "tap_text", "text": {"en-US": "x"}}]}, "every locale"),
        ({**SCRIPT, "steps": [{"do": "press_key", "key": "home"}]}, "key must be one of"),
        ({**SCRIPT, "steps": [{"do": "swipe"}]}, "must be one of"),
    ):
        harness = Harness(tmp_path / message.replace(" ", "-"), profile_data(app_preview=script))
        with pytest.raises(ProfileError, match=message):
            harness.profile()


def test_a_tap_index_may_differ_per_locale(tmp_path: Path):
    """German Material labels the dialog barrier "Schließen" too, so the button is the second."""
    step = {"do": "tap_text", "text": {"en-US": "Close", "de-DE": "Schließen"}}
    script = {**SCRIPT, "steps": [{**step, "index": {"en-US": 0, "de-DE": 1}}]}
    parsed = Harness(tmp_path / "ok", profile_data(app_preview=script)).profile().app_preview

    assert parsed is not None
    assert parsed.steps[0].request("en-US").index == 0
    assert parsed.steps[0].request("de-DE").index == 1
    for index in ({"en-US": 0}, -1, "1", True, {"en-US": 0, "de-DE": -1}):
        bad = {**SCRIPT, "steps": [{**step, "index": index}]}
        harness = Harness(tmp_path / f"bad-{abs(hash(str(index)))}", profile_data(app_preview=bad))
        with pytest.raises(ProfileError, match="index must be"):
            harness.profile()


@needs_ffmpeg
@pytest.mark.parametrize(
    ("slot", "size", "expected"),
    [
        ("APP_IPHONE_61", "1206x2622", (886, 1920)),
        ("APP_IPAD_PRO_3GEN_129", "2064x2752", (1200, 1600)),
    ],
)
def test_encoded_candidate_meets_every_local_rule(tmp_path: Path, slot, size, expected):
    raw = moving_clip(tmp_path / "raw.mov", size)

    check = encode_app_preview(raw, 15.5, slot, tmp_path / "preview.mp4")

    assert not _unexpected(check)
    facts = check.facts
    assert (facts["width"], facts["height"]) == expected
    assert facts["codec"] == "h264" and facts["profile"] == "High" and facts["level"] <= 40
    assert facts["fps"] == facts["average_fps"] == 30.0
    assert 15.0 <= facts["duration"] <= 15.6
    assert facts["audio"]["channels"] == 2 and facts["audio"]["sample_rate"] == 48000


@needs_ffmpeg
def test_a_short_interaction_is_refused_not_padded(tmp_path: Path):
    raw = moving_clip(tmp_path / "raw.mov", "1206x2622")

    with pytest.raises(VideoError, match="nothing is padded"):
        encode_app_preview(raw, 10.6, "APP_IPHONE_61", tmp_path / "preview.mp4")
    assert not (tmp_path / "preview.mp4").exists()


@needs_ffmpeg
def test_a_smaller_recording_is_never_upscaled(tmp_path: Path):
    raw = moving_clip(tmp_path / "raw.mov", "800x1600")

    with pytest.raises(VideoError, match="not upscaled"):
        encode_app_preview(raw, 16.0, "APP_IPHONE_61", tmp_path / "preview.mp4")


@needs_ffmpeg
def test_validator_rejects_the_short_web_format_and_wrong_dimensions(tmp_path: Path):
    """The walkthrough's preview.mp4 (full-resolution, short, quiet) is no App Preview."""
    clip = moving_clip(tmp_path / "web.mp4", "1206x2622", seconds=10.6, rate=20)

    issues = " | ".join(check_app_preview(clip, "APP_IPHONE_61").issues)

    assert "1206x2622 is not 886x1920" in issues
    assert "duration 10.60 s is outside 15-30 s" in issues
    assert "no audio track" in issues
    assert "outside the 10-12 Mbps target" in issues
    good = moving_clip(tmp_path / "raw.mov", "2064x2752")
    tablet = encode_app_preview(good, 15.5, "APP_IPAD_PRO_3GEN_129", tmp_path / "t.mp4")
    assert not _unexpected(tablet)
    wrong_slot = check_app_preview(tmp_path / "t.mp4", "APP_IPHONE_61")
    assert "1200x1600 is not 886x1920 for APP_IPHONE_61" in wrong_slot.issues


def _recorder_for(harness: Harness, tmp_path: Path, wall: float) -> AppPreviewRecorder:
    clip = moving_clip(tmp_path / "clip.mov", "1206x2622")
    times = iter([0.0, wall])

    def recording(udid: str, raw: Path) -> SimulatorRecording:
        return SimulatorRecording(
            udid, raw, _recorder(tmp_path, clip=clip), clock=lambda: next(times)
        )

    return AppPreviewRecorder(
        harness.profile(), SimulatorInventory(harness.simctl), harness._server, recording,
        sleep=lambda _s: None,
    )  # fmt: skip


@needs_ffmpeg
@needs_posix_signals
def test_recorder_taps_through_a_guest_flow_and_back(tmp_path: Path):
    harness = Harness(tmp_path, profile_data(app_preview=SCRIPT))
    harness.on_tap = {
        "Morgenspaziergang": ["Status ändern", "Zurück"],
        "Zurück": ["Morgenspaziergang", "Heute"],
    }

    result = _recorder_for(harness, tmp_path, 16.0).record(harness.out, "APP_IPHONE_61", "de-DE")

    receipt = json.loads(result.receipt.read_text())
    assert result.issues == ()
    taps = [c["text"] for c in harness.apps[-1].commands if c["command"] == "tap_text"]
    assert taps == ["Morgenspaziergang", "Zurück"]
    assert [step["do"] for step in receipt["timeline"]] == ["wait", "tap_text", "tap_text"]
    assert set(receipt["frames"]) == {"first", "middle", "last", "poster"}
    assert receipt["apple_acceptance"].startswith("unverified")
    assert receipt["owner_approval"] == "not recorded by the tool"
    assert "udid" not in receipt["simulator"] and str(tmp_path) not in result.receipt.read_text()
    assert harness.calls("status_bar")[-1][-1] == "clear"


@needs_ffmpeg
@needs_posix_signals
def test_recorder_fails_when_a_tap_does_not_lead_anywhere(tmp_path: Path):
    harness = Harness(tmp_path, profile_data(app_preview=SCRIPT))
    harness.on_tap = {"Morning walk": ["Morning walk", "Today"]}  # nothing opens

    with pytest.raises(LiveError, match="Change status did not appear"):
        _recorder_for(harness, tmp_path, 16.0).record(harness.out, "APP_IPHONE_61", "en-US")
    assert harness.calls("status_bar")[-1][-1] == "clear"


@needs_ffmpeg
def test_cli_check_preview_reports_problems(tmp_path: Path):
    harness = Harness(tmp_path)
    clip = moving_clip(tmp_path / "web.mp4", "1206x2622", seconds=3)

    code = ios_media_cli.main(
        ["check-preview", "--profile", str(harness.profile_path), "--file", str(clip),
         "--slot", "APP_IPHONE_61"]
    )  # fmt: skip

    assert code == ios_media_cli.EXIT_PROBLEMS


@needs_ffmpeg
def test_a_recording_that_lost_frames_is_not_padded(tmp_path: Path):
    raw = moving_clip(tmp_path / "raw.mov", "1206x2622", seconds=5)

    with pytest.raises(VideoError, match="frames were lost"):
        encode_app_preview(raw, 16.0, "APP_IPHONE_61", tmp_path / "preview.mp4")
    # The script's closing still screen explains a raw that ends early by that much.
    check = encode_app_preview(raw, 16.0, "APP_IPHONE_61", tmp_path / "ok.mp4", still_tail=11.0)
    assert not _unexpected(check)


@needs_ffmpeg
def test_a_different_device_class_is_not_cropped_to_fit(tmp_path: Path):
    raw = moving_clip(tmp_path / "raw.mov", "2064x2752")  # iPad picture for an iPhone slot

    with pytest.raises(VideoError, match="cropping"):
        encode_app_preview(raw, 16.0, "APP_IPHONE_61", tmp_path / "preview.mp4")


@needs_ffmpeg
def test_validator_rejects_a_second_video_track(tmp_path: Path):
    good = encode_app_preview(
        moving_clip(tmp_path / "raw.mov", "1206x2622"), 16.0, "APP_IPHONE_61", tmp_path / "a.mp4"
    )
    assert not _unexpected(good)
    doubled = tmp_path / "doubled.mp4"
    ffmpeg.run(
        ["-i", str(tmp_path / "a.mp4"), "-map", "0", "-map", "0:v", "-c", "copy", str(doubled)]
    )

    issues = check_app_preview(doubled, "APP_IPHONE_61").issues

    assert any("one video and one audio track" in issue for issue in issues)


@needs_ffmpeg
def test_recorder_fails_on_an_error_shown_before_recording(tmp_path: Path):
    data = profile_data(app_preview=SCRIPT)
    data["app"]["diagnostics_log"] = "diagnostics.log"
    harness = Harness(tmp_path, data)
    log = tmp_path / "container" / "diagnostics.log"
    harness.simctl.handlers["get_app_container"] = lambda _c: (0, f"{log.parent}\n", "")
    launch = harness.simctl.handlers["launch"]

    def launch_with_error(call: list[str]) -> tuple[int, str, str]:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(
            "2026-12-18T08:00:00Z fixture-start guest-v1\n"
            "2026-12-18T08:00:01Z flutter-error A RenderFlex overflowed by 12 pixels\n"
        )
        return launch(call)

    harness.simctl.handlers["launch"] = launch_with_error

    with pytest.raises(LiveError, match="errors before recording"):
        _recorder_for(harness, tmp_path, 16.0).record(harness.out, "APP_IPHONE_61", "en-US")


@needs_ffmpeg
def test_validator_rejects_a_data_or_subtitle_track(tmp_path: Path):
    encode_app_preview(
        moving_clip(tmp_path / "raw.mov", "1206x2622"), 16.0, "APP_IPHONE_61", tmp_path / "a.mp4"
    )
    subtitles = tmp_path / "s.srt"
    subtitles.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n")
    tracked = tmp_path / "tracked.mp4"
    ffmpeg.run(
        ["-i", str(tmp_path / "a.mp4"), "-i", str(subtitles), "-map", "0", "-map", "1"]
        + ["-c", "copy", "-c:s", "mov_text", str(tracked)]
    )

    issues = check_app_preview(tracked, "APP_IPHONE_61").issues

    assert any("one video and one audio track" in issue for issue in issues)
