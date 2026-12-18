"""Tests for emulator state reporting and process cleanup."""

import subprocess
from unittest.mock import MagicMock

import pytest
from android_fakes import env_with_sdk, fake_sdk

from screenshot_tool import android_emulator_lifecycle
from screenshot_tool.android_emulator import AndroidEmulator
from screenshot_tool.live_types import LiveError


def test_device_state_reports_adb_and_owned_process_state():
    runner = MagicMock(spec=subprocess)
    emulator = AndroidEmulator(runner=runner)
    emulator._serial = "emulator-5554"
    emulator._owns_emulator = True
    emulator._process = MagicMock(spec=subprocess.Popen)
    emulator._process.poll.return_value = 17
    emulator.running_serials = MagicMock(return_value=[])

    assert emulator.device_state() == (
        "emulator-5554 is not listed by adb; emulator process exited with code 17"
    )


def test_device_state_reports_listed_emulator():
    runner = MagicMock(spec=subprocess)
    emulator = AndroidEmulator(runner=runner)
    emulator._serial = "emulator-5554"
    emulator.running_serials = MagicMock(return_value=["emulator-5554"])

    assert emulator.device_state() == "emulator-5554 is still listed by adb"


def test_device_state_reports_adb_timeout_and_bounds_query(tmp_path):
    sdk = fake_sdk(tmp_path / "sdk")
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = subprocess.TimeoutExpired(["adb", "devices"], 30)
    emulator = AndroidEmulator(runner=runner, environ=env_with_sdk(sdk))
    emulator._serial = "emulator-5554"

    assert "could not query adb" in emulator.device_state()
    assert runner.run.call_args.kwargs["timeout"] == 30.0


def test_avd_name_adb_timeout_names_command(tmp_path):
    sdk = fake_sdk(tmp_path / "sdk")
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = subprocess.TimeoutExpired(["adb", "emu", "avd", "name"], 30)
    emulator = AndroidEmulator(runner=runner, environ=env_with_sdk(sdk))

    with pytest.raises(LiveError, match=r"adb.*emu.*avd.*name"):
        emulator.avd_name("emulator-5554")


def test_logcat_stops_without_shutting_down_reused_emulator(tmp_path, monkeypatch, stub_android_sdk):
    runner = MagicMock(spec=subprocess)
    logcat_process = MagicMock(spec=subprocess.Popen)
    logcat_process.poll.return_value = None
    runner.Popen.return_value = logcat_process
    emulator = AndroidEmulator(runner=runner, log_dir=tmp_path / "session")
    emulator.device_states = MagicMock(return_value={"emulator-5554": "device"})
    emulator.avd_name = MagicMock(return_value="Pixel_9")
    emulator._wait_for_boot = MagicMock()
    emulator._keep_awake = MagicMock()
    monkeypatch.setattr(android_emulator_lifecycle, "package_manager_seconds", lambda *_args: 0)

    emulator.ensure("Pixel_9", headless=False, timeout=5)
    emulator.stop()

    logcat_process.terminate.assert_called_once_with()
    assert not any("emu" in call.args[0] for call in runner.run.call_args_list)
