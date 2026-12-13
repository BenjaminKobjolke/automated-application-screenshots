"""Tests for reusing an already running Android emulator and restoring its settings."""

import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from android_fakes import completed, env_with_sdk, fake_sdk

from screenshot_tool.android_emulator import AndroidEmulator


def _reused_emulator(
    tmp_path: Path,
    *,
    serial: str = "emulator-5554",
    avd: str = "Pixel_9_Demos",
    saved_value: str = "0",
    trailing: int = 3,
) -> tuple[str, MagicMock, AndroidEmulator]:
    """Fake one online emulator that boots, passes the health check and keeps awake."""
    sdk = fake_sdk(tmp_path / "sdk")
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [
        completed(f"List of devices attached\n{serial}\tdevice\n"),
        completed(f"{avd}\n"),
        completed(),
        completed("1\n"),
        completed("package:/system/framework/framework-res.apk\n"),
        completed(f"{saved_value}\n"),
        *(completed() for _ in range(trailing)),
    ]
    adb = str(sdk / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb"))
    return adb, runner, AndroidEmulator(runner=runner, environ=env_with_sdk(sdk))


def test_ensure_reuses_running_emulator_without_starting_one(tmp_path: Path):
    _adb, runner, emulator = _reused_emulator(
        tmp_path, serial="emulator-5556", avd="Pixel_8_API_35"
    )

    assert emulator.ensure("Pixel_8_API_35", headless=True, timeout=5) == "emulator-5556"
    runner.Popen.assert_not_called()


def test_ensure_without_avd_reuses_any_running_emulator(tmp_path: Path):
    _adb, runner, emulator = _reused_emulator(tmp_path)

    assert emulator.ensure(None, headless=False, timeout=5) == "emulator-5554"
    runner.Popen.assert_not_called()


def test_ensure_keeps_screen_awake_after_boot(tmp_path: Path):
    adb, runner, emulator = _reused_emulator(tmp_path)

    assert emulator.ensure(None, headless=False, timeout=5) == "emulator-5554"

    assert [call.args[0] for call in runner.run.call_args_list[5:]] == [
        [
            adb,
            "-s",
            "emulator-5554",
            "shell",
            "settings",
            "get",
            "global",
            "stay_on_while_plugged_in",
        ],
        [adb, "-s", "emulator-5554", "shell", "svc", "power", "stayon", "true"],
        [adb, "-s", "emulator-5554", "shell", "input", "keyevent", "KEYCODE_WAKEUP"],
        [adb, "-s", "emulator-5554", "shell", "wm", "dismiss-keyguard"],
    ]


@pytest.mark.parametrize(
    ("saved_value", "restore_operation", "restore_value"),
    [("0", "put", "0"), ("null", "delete", None)],
)
def test_stop_restores_stay_on_setting_of_reused_emulator(
    tmp_path: Path, saved_value: str, restore_operation: str, restore_value: str | None
):
    adb, runner, emulator = _reused_emulator(tmp_path, saved_value=saved_value, trailing=4)
    emulator.ensure(None, headless=False, timeout=5)

    emulator.stop()

    restore = runner.run.call_args_list[-1]
    expected_restore = [
        adb,
        "-s",
        "emulator-5554",
        "shell",
        "settings",
        restore_operation,
        "global",
        "stay_on_while_plugged_in",
    ]
    if restore_value is not None:
        expected_restore.append(restore_value)
    assert restore.args[0] == expected_restore
    assert restore.kwargs == {
        "capture_output": True,
        "check": False,
        "text": True,
        "timeout": 30.0,
    }
    assert not any("emu" in call.args[0] for call in runner.run.call_args_list[-1:])
