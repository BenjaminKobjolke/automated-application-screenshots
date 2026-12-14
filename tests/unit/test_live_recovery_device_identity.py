"""Tests for the emulator identity, ADB inventory and launch-command helpers used by recovery."""

import subprocess
from unittest.mock import MagicMock

import psutil
import pytest
from android_fakes import completed

from screenshot_tool import android_emulator_host
from screenshot_tool.android_emulator_owned import ProcessIdentity
from screenshot_tool.live_recovery_adb import read_device_inventory
from screenshot_tool.live_recovery_device_identity import avd_processes, process_serial
from screenshot_tool.live_types import LiveError


def test_owned_launch_can_disable_snapshot_loading_without_changing_default():
    class CommandHost:
        def _emulator_path(self):
            return "emulator"

    host = CommandHost()

    ordinary = android_emulator_host.emulator_command(host, "Pixel_9", True, None)
    recovery = android_emulator_host.emulator_command(
        host, "Pixel_9", True, None, no_snapshot_load=True
    )

    assert "-no-snapshot-save" in ordinary
    assert "-no-snapshot-load" not in ordinary
    assert "-no-snapshot-save" in recovery
    assert "-no-snapshot-load" in recovery


def test_recorded_default_console_port_is_derived_from_emulator_arguments():
    process = MagicMock(spec=psutil.Process)
    process.cmdline.return_value = ["emulator", "-avd", "Pixel_9_Isolated"]

    assert process_serial(process, "Pixel_9_Isolated") == "emulator-5554"


def test_adb_inventory_ignores_readable_physical_devices():
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed(
        "List of devices attached\nphysical-123\tdevice\nemulator-5554\toffline\n"
    )

    assert read_device_inventory(runner, "adb", timeout=3) == {"emulator-5554": "offline"}


class _ListedProcess:
    def __init__(self, name, cmdline):
        self.info = {"pid": 42, "create_time": 1.0, "name": name, "cmdline": cmdline}


def test_process_scan_refuses_an_emulator_whose_command_line_is_unreadable(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        psutil, "process_iter", lambda _attrs: [_ListedProcess("qemu-system-x86_64.exe", None)]
    )

    with pytest.raises(LiveError, match="process inventory is unreadable"):
        avd_processes("Pixel_9_Isolated")


def test_process_scan_excludes_unreadable_processes_that_are_not_emulators(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        psutil,
        "process_iter",
        lambda _attrs: [
            _ListedProcess("csrss.exe", None),
            _ListedProcess("emulator.exe", ["emulator", "-avd", "Pixel_9_Isolated"]),
        ],
    )

    assert avd_processes("Pixel_9_Isolated") == [ProcessIdentity(42, 1.0, "Pixel_9_Isolated")]
