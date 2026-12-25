"""Tests for the emulator identity, ADB inventory and launch-command helpers used by recovery."""

import subprocess
from unittest.mock import MagicMock

import psutil
import pytest
from android_fakes import completed

from screenshot_tool import android_emulator_host
from screenshot_tool.android_emulator_owned import ProcessIdentity
from screenshot_tool.live_recovery_adb import (
    parse_avd_name_reply,
    read_avd_name,
    read_device_inventory,
)
from screenshot_tool.live_recovery_device_identity import avd_processes, process_serial
from screenshot_tool.live_types import LiveError


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ("Pixel_9_Demos\r\r\nOK\r\r\n", "Pixel_9_Demos"),
        ("Pixel_9_Demos\n", "Pixel_9_Demos"),
        ("", None),
        ("OK\n", None),
        ("OK\nOK\n", None),
        ("A\nB\nOK\n", None),
        ("KO: unknown command\n", None),
    ],
)
def test_parse_avd_name_reply_ignores_only_a_trailing_ok_line(stdout, expected):
    assert parse_avd_name_reply(stdout) == expected


def test_read_avd_name_accepts_real_adb_reply():
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed("Pixel_9_Demos\r\r\nOK\r\r\n")

    assert read_avd_name(runner, "adb", "emulator-5554", timeout=3) == "Pixel_9_Demos"


@pytest.mark.parametrize(
    ("stdout", "returncode"),
    [("Pixel_9_Demos\n", 1), ("Pixel_9_Demos\nOther_AVD\n", 0)],
)
def test_read_avd_name_rejects_failed_or_ambiguous_reply(stdout, returncode):
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = subprocess.CompletedProcess([], returncode, stdout, "")

    with pytest.raises(LiveError, match="recovery AVD identity is unconfirmed"):
        read_avd_name(runner, "adb", "emulator-5554", timeout=3)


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
    def __init__(self, name, cmdline, create_time=1.0):
        self.info = {"pid": 42, "name": name, "cmdline": cmdline}
        self._create_time = create_time

    def create_time(self):
        if isinstance(self._create_time, Exception):
            raise self._create_time
        return self._create_time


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


def test_process_scan_reads_start_times_only_for_the_matching_emulator(
    monkeypatch: pytest.MonkeyPatch,
):
    # Windows needs ~30 ms per foreign process for this value, which added seconds to every scan.
    requested: list[str] = []
    unread = AssertionError("start time of an unrelated process was read")

    def listed(attrs):
        requested.extend(attrs)
        return [
            _ListedProcess("csrss.exe", None, unread),
            _ListedProcess("emulator.exe", ["emulator", "-avd", "Other_AVD"], unread),
            _ListedProcess("emulator.exe", ["emulator", "-avd", "Pixel_9_Isolated"]),
        ]

    monkeypatch.setattr(psutil, "process_iter", listed)

    assert avd_processes("Pixel_9_Isolated") == [ProcessIdentity(42, 1.0, "Pixel_9_Isolated")]
    assert "create_time" not in requested


def test_process_scan_skips_a_matching_emulator_that_exited_during_the_scan(
    monkeypatch: pytest.MonkeyPatch,
):
    gone = _ListedProcess("emulator.exe", ["emulator", "-avd", "Pixel_9_Isolated"], psutil.NoSuchProcess(42))
    monkeypatch.setattr(psutil, "process_iter", lambda _attrs: [gone])

    assert avd_processes("Pixel_9_Isolated") == []


@pytest.mark.parametrize("error", [psutil.AccessDenied(42), psutil.ZombieProcess(42)])
def test_process_scan_refuses_a_matching_emulator_whose_start_time_is_unreadable(
    monkeypatch: pytest.MonkeyPatch, error: psutil.Error
):
    listed = _ListedProcess("emulator.exe", ["emulator", "-avd", "Pixel_9_Isolated"], error)
    monkeypatch.setattr(psutil, "process_iter", lambda _attrs: [listed])

    with pytest.raises(LiveError, match="process inventory is unreadable"):
        avd_processes("Pixel_9_Isolated")
