"""Live configuration for the iOS Simulator target."""

import json

import pytest

from screenshot_tool.config import load_config
from screenshot_tool.live_config import LiveTarget, automation_host, device_id
from screenshot_tool.live_settings_data import settings_from_data, settings_to_data


def _load(tmp_path, live):
    path = tmp_path / "app.json"
    path.write_text(json.dumps({"output_dir": "shots", "live": live}), encoding="utf-8")
    return load_config(path).live


def test_ios_simulator_target_keeps_the_simulator_selector(tmp_path):
    settings = _load(
        tmp_path,
        {"target": "ios_simulator", "port": 8767, "simulator": "GoRabbits Media iPhone 17 Pro"},
    )

    assert settings is not None
    assert settings.target is LiveTarget.IOS_SIMULATOR
    assert settings.simulator == "GoRabbits Media iPhone 17 Pro"


def test_ios_simulator_target_requires_a_simulator(tmp_path):
    with pytest.raises(SystemExit, match=r"live.simulator .* is required for ios_simulator"):
        _load(tmp_path, {"target": "ios_simulator", "port": 8767})


@pytest.mark.parametrize("simulator", ["", "   ", 7])
def test_simulator_must_be_a_non_empty_string(tmp_path, simulator):
    with pytest.raises(SystemExit, match=r"live.simulator must be a non-empty string"):
        _load(tmp_path, {"target": "ios_simulator", "port": 8767, "simulator": simulator})


def test_other_targets_ignore_a_missing_simulator(tmp_path):
    settings = _load(tmp_path, {"target": "android_emulator", "port": 8766})

    assert settings is not None
    assert settings.simulator is None


def test_unknown_target_lists_ios_simulator(tmp_path):
    with pytest.raises(SystemExit, match=r"'ios_simulator'"):
        _load(tmp_path, {"target": "ios_device", "port": 8767})


def test_simulator_reaches_the_tool_over_loopback():
    assert automation_host(LiveTarget.IOS_SIMULATOR, 8767) == "127.0.0.1:8767"


def test_device_id_is_the_simulator_udid():
    udid = "DA1AFD58-EA71-4CD6-B246-9C8B1BACB9E0"
    assert device_id(LiveTarget.IOS_SIMULATOR, udid) == udid
    with pytest.raises(ValueError, match="UDID is required for ios_simulator"):
        device_id(LiveTarget.IOS_SIMULATOR)


def test_detached_sessions_keep_the_simulator_selector(tmp_path):
    settings = _load(
        tmp_path,
        {"target": "ios_simulator", "port": 8767, "simulator": "GoRabbits Media iPhone 17 Pro"},
    )
    assert settings is not None

    restored = settings_from_data(json.dumps(settings_to_data(settings)))

    assert restored == settings


def test_detached_data_from_an_older_tool_has_no_simulator():
    data = {
        "target": "android_emulator",
        "port": 8766,
        "avd": "Pixel",
        "devices": {},
        "headless": False,
        "flutter": ["flutter"],
        "run_args": [],
        "project_dir": ".",
        "app_settings": {},
        "start_timeout": 900,
    }
    assert settings_from_data(json.dumps(data)).simulator is None
