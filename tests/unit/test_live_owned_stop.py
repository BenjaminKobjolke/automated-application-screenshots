"""Tests that owned cleanup stops only processes and serials its reservation recorded."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from live_owned_fakes import claim_owned

from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.process_tree import ProcessIdentity


def test_process_identity_mismatch_does_not_kill_reused_pid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    identity = ProcessIdentity(123, 10.0, "owned-process")
    claim_owned(folder, store, server=identity)
    monkeypatch.setattr(ProcessIdentity, "is_alive_match", lambda _self: False)
    monkeypatch.setattr(live_owned_stop, "kill_process_tree", lambda _pid: pytest.fail("mismatched PID killed"))
    monkeypatch.setattr(live_owned_stop, "_run_adb", lambda *_args, **_kwargs: pytest.fail("adb called"))

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "stopped"
    assert store.held_avd("Pixel_9_Demos") is None
    assert OwnedSession.read_owner_record(folder) is None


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
    identity_matches = iter([True, False])
    monkeypatch.setattr(ProcessIdentity, "is_alive_match", lambda _self: next(identity_matches))
    killed: list[int] = []
    monkeypatch.setattr(live_owned_stop, "kill_process_tree", killed.append)
    monkeypatch.setattr(live_owned_stop, "_run_adb", lambda args, **_kwargs: subprocess.CompletedProcess(args, 0, "", ""))
    monkeypatch.setattr(live_owned_stop, "_serial_is_listed", lambda *_args: False)

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "stopped"
    assert killed == [456]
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
    identity_matches = iter([True, False])
    monkeypatch.setattr(ProcessIdentity, "is_alive_match", lambda _self: next(identity_matches))
    killed: list[int] = []
    monkeypatch.setattr(live_owned_stop, "kill_process_tree", killed.append)

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "stopped"
    assert killed == [789]
    assert store.held_avd("Pixel_9_Demos") is None


def test_unconfirmed_emulator_shutdown_keeps_error_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, serial="emulator-5554")
    monkeypatch.setattr(live_owned_stop, "_run_adb", lambda args, **_kwargs: subprocess.CompletedProcess(args, 0, "Pixel_9_Demos\n", ""))
    monkeypatch.setattr(live_owned_stop, "_serial_is_listed", lambda *_args: True)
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
    assert calls == [["adb", "-s", "emulator-5554", "emu", "avd", "name"]]
    assert store.held_avd("Pixel_9_Demos") is None
