"""Tests for selecting an Android emulator graphics mode."""

import json
from pathlib import Path

import pytest

from screenshot_tool.live_config import EMULATOR_GPU_MODES, LiveTarget, parse_live
from screenshot_tool.live_settings_data import settings_from_data, settings_to_data


@pytest.mark.parametrize("gpu", sorted(EMULATOR_GPU_MODES))
def test_parse_live_accepts_supported_gpu_modes(tmp_path: Path, gpu: str):
    settings = parse_live(
        tmp_path / "config.json",
        {"target": "android_emulator", "port": 8767, "gpu": gpu},
    )

    assert settings.gpu == gpu


def test_parse_live_defaults_gpu_to_none(tmp_path: Path):
    settings = parse_live(
        tmp_path / "config.json", {"target": "android_emulator", "port": 8767}
    )

    assert settings.gpu is None


@pytest.mark.parametrize("gpu", ["fast", 1])
def test_parse_live_rejects_invalid_gpu_modes(tmp_path: Path, gpu: object):
    with pytest.raises(SystemExit, match=r"live\.gpu must be one of"):
        parse_live(
            tmp_path / "config.json",
            {"target": "android_emulator", "port": 8767, "gpu": gpu},
        )


def test_detached_settings_round_trip_gpu_mode(tmp_path: Path):
    settings = parse_live(
        tmp_path / "config.json",
        {"target": "android_emulator", "port": 8767, "gpu": "host"},
    )

    restored = settings_from_data(json.dumps(settings_to_data(settings)))

    assert restored.gpu == "host"


def test_detached_settings_without_gpu_load_as_none(tmp_path: Path):
    settings = parse_live(
        tmp_path / "config.json", {"target": "android_emulator", "port": 8767}
    )
    data = settings_to_data(settings)
    data.pop("gpu")

    restored = settings_from_data(json.dumps(data))

    assert restored.target is LiveTarget.ANDROID_EMULATOR
    assert restored.gpu is None
