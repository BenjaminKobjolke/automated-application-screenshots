"""Unit tests for the ``recorder`` and ``audio`` keys of a demo."""

import json

import pytest
from demo_config_data import DEMO_ONLY, write_config

from screenshot_tool import config


def _ffmpeg_config(tmp_path, **demo_overrides):
    (tmp_path / "scene.wav").write_bytes(b"riff")
    data = json.loads(json.dumps(DEMO_ONLY))
    data["demos"] = [
        {
            "id": 701,
            "name": "scene",
            "fps": 30,
            "formats": ["mp4"],
            "recorder": "ffmpeg",
            "audio": "scene.wav",
            **demo_overrides,
        }
    ]
    return data


def test_recorder_defaults_to_frames_without_audio(tmp_path):
    settings = config.load_config(write_config(tmp_path, DEMO_ONLY))
    assert settings.demos[0].recorder == "frames"
    assert settings.demos[0].audio is None


def test_ffmpeg_recorder_resolves_audio_next_to_the_config(tmp_path):
    settings = config.load_config(write_config(tmp_path, _ffmpeg_config(tmp_path)))
    assert settings.demos[0].recorder == "ffmpeg"
    assert settings.demos[0].audio == (tmp_path / "scene.wav").resolve()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"recorder": "obs"}, "recorder"),
        ({"recorder": "frames"}, "audio"),
        ({"audio": "missing.wav"}, "audio file not found"),
        ({"formats": ["gif", "mp4"]}, "ffmpeg"),
        ({"formats": ["png"]}, "ffmpeg"),
        ({"fps": 0}, "ffmpeg"),
        ({"crop": {"top": 4}}, "ffmpeg"),
        ({"scale_to_window_size": True, "width": 640, "height": 420}, "ffmpeg"),
        ({"min_capture_size": {"width": 10, "height": 10}}, "ffmpeg"),
    ],
)
def test_ffmpeg_recorder_rejects_what_it_cannot_honor(tmp_path, overrides, message):
    data = _ffmpeg_config(tmp_path, **overrides)
    with pytest.raises(SystemExit, match=message):
        config.load_config(write_config(tmp_path, data))


def test_ffmpeg_recorder_is_launch_mode_only(tmp_path):
    data = _ffmpeg_config(tmp_path)
    del data["launch"]
    data["network"] = {"port": 8765}
    with pytest.raises(SystemExit, match="launch"):
        config.load_config(write_config(tmp_path, data))
