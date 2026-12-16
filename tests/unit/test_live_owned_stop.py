"""Tests that owned cleanup stops only processes and serials its reservation recorded."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import psutil
import pytest
from live_owned_fakes import claim_owned

from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.process_tree import (
    ProcessIdentity,
    ProcessObservation,
    ProcessObservationKind,
)


def test_process_identity_mismatch_does_not_kill_reused_pid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    identity = ProcessIdentity(123, 10.0, "owned-process")
    claim_owned(folder, store, server=identity)
    monkeypatch.setattr(
        live_owned_stop,
        "observe_process",
        lambda _identity: ProcessObservation(ProcessObservationKind.REUSED),
    )
    monkeypatch.setattr(live_owned_stop, "kill_process_tree", lambda _process: pytest.fail("mismatched PID killed"))
    monkeypatch.setattr(live_owned_stop, "_run_adb", lambda *_args, **_kwargs: pytest.fail("adb called"))

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "stopped"
    assert store.held_avd("Pixel_9_Demos") is None
    assert OwnedSession.read_owner_record(folder) is None


def test_unreadable_process_tree_keeps_reservation_claimed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    identity = ProcessIdentity(123, 10.0, "owned-process")
    claim_owned(folder, store, server=identity)
    monkeypatch.setattr(
        live_owned_stop,
        "observe_process",
        lambda _identity: ProcessObservation(ProcessObservationKind.MATCHING, object()),
    )
    monkeypatch.setattr(
        live_owned_stop,
        "kill_process_tree",
        lambda _process: (_ for _ in ()).throw(psutil.AccessDenied(123)),
    )

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.ok is False
    assert result.reason == "process_identity_unreadable"
    assert store.held_avd("Pixel_9_Demos").state is ReservationState.ERROR


def test_partial_start_reservation_without_owner_record_is_cleaned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    identity = ProcessIdentity(456, 11.0, "emulator")
    folder.mkdir()
    assert store.acquire("Pixel_9_Demos", "owner-a", "generation-a", folder) is not None
    assert store.update("Pixel_9_Demos", "generation-a", emulator=identity)
    identity_matches = iter(
        [
            ProcessObservation(ProcessObservationKind.MATCHING, object()),
            ProcessObservation(ProcessObservationKind.ABSENT),
        ]
    )
    monkeypatch.setattr(live_owned_stop, "observe_process", lambda _identity: next(identity_matches))
    killed: list[object] = []
    monkeypatch.setattr(live_owned_stop, "kill_process_tree", killed.append)
    monkeypatch.setattr(live_owned_stop, "_run_adb", lambda args, **_kwargs: subprocess.CompletedProcess(args, 0, "", ""))

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "stopped"
    assert len(killed) == 1
    assert store.held_avd("Pixel_9_Demos") is None


def test_emulator_recorded_after_listing_is_stopped_after_fencing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    late_identity = ProcessIdentity(789, 12.0, "emulator")
    real_update = store.update

    def record_before_fence(avd: str, generation: str, **changes: Any) -> bool:
        if changes.get("state") is ReservationState.STOPPING:
            assert real_update(avd, generation, emulator=late_identity)
        return real_update(avd, generation, **changes)

    monkeypatch.setattr(store, "update", record_before_fence)
    identity_matches = iter(
        [
            ProcessObservation(ProcessObservationKind.MATCHING, object()),
            ProcessObservation(ProcessObservationKind.ABSENT),
        ]
    )
    monkeypatch.setattr(live_owned_stop, "observe_process", lambda _identity: next(identity_matches))
    killed: list[object] = []
    monkeypatch.setattr(live_owned_stop, "kill_process_tree", killed.append)

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "stopped"
    assert len(killed) == 1
    assert store.held_avd("Pixel_9_Demos") is None


def test_unconfirmed_emulator_shutdown_keeps_error_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    identity = ProcessIdentity(123, 10.0, "Pixel_9_Demos")
    claim_owned(folder, store, serial="emulator-5554", emulator=identity)

    class Process:
        def cmdline(self) -> list[str]:
            return ["emulator", "-avd", "Pixel_9_Demos", "-port", "5554"]

    monkeypatch.setattr(
        live_owned_stop,
        "observe_process",
        lambda _identity: ProcessObservation(ProcessObservationKind.MATCHING, Process()),
    )

    def run_adb(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        output = (
            "List of devices attached\nemulator-5554 device\n"
            if args[-1] == "devices"
            else "Pixel_9_Demos\n"
        )
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(live_owned_stop, "find_sdk_program", lambda *_args: "adb")
    monkeypatch.setattr(live_owned_stop, "_run_adb", run_adb)
    monkeypatch.setattr(live_owned_stop, "SHUTDOWN_TIMEOUT_SECONDS", 0.0)

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.ok is False
    assert store.held_avd("Pixel_9_Demos").state is ReservationState.ERROR
    assert OwnedSession.read_owner_record(folder) is not None


def test_serial_reused_for_another_avd_is_never_killed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, serial="emulator-5554")
    calls: list[list[str]] = []
    monkeypatch.setattr(live_owned_stop, "find_sdk_program", lambda *_args: "adb")

    def run_adb(args: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "Pixel_9_Isolated\n", "")

    monkeypatch.setattr(live_owned_stop, "_run_adb", run_adb)

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "stopped"
    assert calls == []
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
