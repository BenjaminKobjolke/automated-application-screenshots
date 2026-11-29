"""Tests for opt-in minimum dimensions on saved desktop captures."""

import json

import pytest
from demo_config_data import DEMO_ONLY, write_config

from screenshot_tool import config
from screenshot_tool.image_fit import size_shortfall

MINIMUM = {"width": 1280, "height": 768}


def _copy_demo_config():
    return json.loads(json.dumps(DEMO_ONLY))


def test_top_level_minimum_applies_with_per_demo_override_and_null(tmp_path):
    data = _copy_demo_config()
    data["min_capture_size"] = MINIMUM
    data["demos"][0]["min_capture_size"] = {"width": 1600, "height": 900}
    data["demos"][1]["min_capture_size"] = None

    settings = config.load_config(write_config(tmp_path, data))

    assert settings.demos[0].min_capture_size == (1600, 900)
    assert settings.demos[1].min_capture_size is None


def test_top_level_minimum_applies_to_each_demo(tmp_path):
    data = _copy_demo_config()
    data["min_capture_size"] = MINIMUM

    settings = config.load_config(write_config(tmp_path, data))

    assert [demo.min_capture_size for demo in settings.demos] == [(1280, 768)] * 2


def test_minimum_defaults_to_none(tmp_path):
    settings = config.load_config(write_config(tmp_path, DEMO_ONLY))

    assert all(demo.min_capture_size is None for demo in settings.demos)


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"width": 1280},
        {"height": 768},
        {"width": 0, "height": 768},
        {"width": 1280, "height": -1},
        {"width": True, "height": 768},
        {"width": 1280, "height": False},
        {"width": 1280.0, "height": 768},
        {"width": "1280", "height": 768},
    ],
)
def test_invalid_minimum_is_rejected(tmp_path, bad):
    data = _copy_demo_config()
    data["demos"][0]["min_capture_size"] = bad

    with pytest.raises(SystemExit, match="min_capture_size"):
        config.load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("location", ["top-level", "per-demo"])
def test_minimum_must_be_an_object_or_null(tmp_path, location):
    data = _copy_demo_config()
    if location == "top-level":
        data["min_capture_size"] = "1280x768"
    else:
        data["demos"][0]["min_capture_size"] = "1280x768"

    with pytest.raises(SystemExit, match="min_capture_size"):
        config.load_config(write_config(tmp_path, data))


@pytest.mark.parametrize("mode", ["network", "web"])
def test_minimum_is_rejected_for_non_launch_modes(tmp_path, mode):
    data = _copy_demo_config()
    del data["launch"]
    data[mode] = {"port": 5000} if mode == "network" else {}
    data["demos"][0]["min_capture_size"] = MINIMUM

    with pytest.raises(SystemExit, match="min_capture_size"):
        config.load_config(write_config(tmp_path, data))


def test_minimum_cannot_exceed_scaled_output_size(tmp_path):
    data = _copy_demo_config()
    data["demos"][0]["scale_to_window_size"] = True
    data["demos"][0]["min_capture_size"] = MINIMUM

    with pytest.raises(SystemExit, match="min_capture_size"):
        config.load_config(write_config(tmp_path, data))


@pytest.mark.parametrize(
    ("actual", "minimum", "is_shortfall"),
    [
        ((1280, 768), (1280, 768), False),
        ((1920, 1080), (1280, 768), False),
        ((1024, 768), (1280, 768), True),
        ((1280, 600), (1280, 768), True),
        ((1024, 600), (1280, 768), True),
    ],
)
def test_size_shortfall_checks_both_dimensions(actual, minimum, is_shortfall):
    result = size_shortfall("still 'home'", actual, minimum)

    if is_shortfall:
        assert result is not None
        assert "1024x600" in result or f"{actual[0]}x{actual[1]}" in result
        assert "1280x768" in result
    else:
        assert result is None
