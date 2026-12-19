"""Tests for owned-stop ADB device classification and serial safety."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from live_owned_fakes import claim_owned

from screenshot_tool.live_reservations import ReservationStore


def test_serial_reused_for_another_avd_is_never_killed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, serial="emulator-5554")
    calls: list[list[str]] = []
    monkeypatch.setattr(live_owned_stop, "find_sdk_program", lambda *_args: "adb")

    def run_adb(
        args: list[str], *, timeout: float = live_owned_stop._ADB_TIMEOUT_SECONDS
    ) -> subprocess.CompletedProcess[str]:
        del timeout
        calls.append(args)
        output = (
            "List of devices attached\nemulator-5554 device\n"
            if args[-1] == "devices"
            else "Pixel_9_Isolated\r\r\nOK\r\r\n"
        )
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(live_owned_stop, "_run_adb", run_adb)
    monkeypatch.setattr(live_owned_stop, "confirm_serial_gone", lambda _serial, _avd: True)

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "stopped"
    assert not any(args[-2:] == ["emu", "kill"] for args in calls)
    assert store.held_avd("Pixel_9_Demos") is None


@pytest.mark.parametrize(
    ("output", "returncode", "expected"),
    [
        ("List of devices attached\n", 0, "absent"),
        ("List of devices attached\nemulator-5554 offline\n", 0, "offline"),
        ("broken inventory\n", 0, "unreadable"),
        ("List of devices attached\nemulator-5554 device\n", 1, "unreadable"),
    ],
)
def test_device_inventory_is_validated_before_avd_lookup(
    monkeypatch: pytest.MonkeyPatch, output: str, returncode: int, expected: str
) -> None:
    from screenshot_tool import live_owned_stop

    calls: list[list[str]] = []

    def run_adb(args: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, returncode, output, "")

    monkeypatch.setattr(live_owned_stop, "_run_adb", run_adb)

    result = live_owned_stop._observe_device("adb", "emulator-5554", "Pixel_9_Demos")

    assert result.kind.value == expected
    assert calls == [["adb", "devices"]]


def test_online_inventory_reads_avd_name_and_classifies_foreign_serial(monkeypatch: pytest.MonkeyPatch) -> None:
    from screenshot_tool import live_owned_stop

    calls: list[list[str]] = []

    def run_adb(args: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        output = (
            "List of devices attached\nemulator-5554 device\n"
            if args[-1] == "devices"
            else "Other_AVD\r\r\nOK\r\r\n"
        )
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(live_owned_stop, "_run_adb", run_adb)

    result = live_owned_stop._observe_device("adb", "emulator-5554", "Pixel_9_Demos")

    assert result.kind.value == "foreign"
    assert result.avd == "Other_AVD"
    assert calls == [
        ["adb", "devices"],
        ["adb", "-s", "emulator-5554", "emu", "avd", "name"],
    ]


def test_owned_stop_avd_reader_accepts_real_adb_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    from screenshot_tool import live_owned_stop

    monkeypatch.setattr(
        live_owned_stop,
        "_run_adb",
        lambda args: subprocess.CompletedProcess(
            args, 0, "Pixel_9_Demos\r\r\nOK\r\r\n", ""
        ),
    )

    assert live_owned_stop._read_avd_name("adb", "emulator-5554") == "Pixel_9_Demos"


def test_process_to_serial_association_requires_avd_and_console_port() -> None:
    from screenshot_tool import live_owned_stop

    class Process:
        def __init__(self, command: list[str]):
            self.command = command

        def cmdline(self) -> list[str]:
            return self.command

    command = ["emulator", "-avd", "Pixel_9_Demos", "-port", "5556"]

    assert live_owned_stop._process_names_serial(
        Process(command), "Pixel_9_Demos", "emulator-5556"
    )
    assert not live_owned_stop._process_names_serial(
        Process(command), "Pixel_9_Demos", "emulator-5554"
    )
    assert not live_owned_stop._process_names_serial(
        Process(command), "Other_AVD", "emulator-5556"
    )
