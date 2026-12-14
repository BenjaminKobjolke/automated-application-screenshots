"""Focused tests for generation-scoped cleanup of shared live sessions."""

from __future__ import annotations

from pathlib import Path

import pytest
from live_owned_fakes import claim_owned

from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_ownership import OWNER_RECORD_NAME, OwnedSession
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.process_tree import (
    ProcessIdentity,
    ProcessObservation,
    ProcessObservationKind,
)


def test_absent_or_invalid_owner_and_ordinary_folder_are_noops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    absent = tmp_path / "absent"
    monkeypatch.setattr(live_owned_stop, "_run_adb", lambda *_args: pytest.fail("adb called"))
    assert live_owned_cleanup.cleanup_owned(absent, None).action == "noop"
    assert live_owned_cleanup.cleanup_owned(absent, "../bad").action == "noop"

    ordinary = tmp_path / "ordinary"
    ordinary.mkdir()
    marker = ordinary / "live-session.json"
    marker.write_text("ordinary", encoding="utf-8")
    before = marker.read_bytes()
    assert live_owned_cleanup.cleanup_owned(ordinary, "owner-a").action == "noop"
    assert marker.read_bytes() == before

    session_folder = tmp_path / "ordinary-with-session"
    session_folder.mkdir()
    SessionFile(1234, "secret", 123, 5.0).write(session_folder)
    session_path = session_folder / "live-session.json"
    before_session = session_path.read_bytes()
    session_store = ReservationStore(tmp_path / "reservations-with-ordinary-session")
    assert session_store.acquire("Pixel_9_Demos", "owner-a", "generation-a", session_folder)
    assert live_owned_cleanup.cleanup_owned(session_folder, "owner-a", store=session_store).action == "noop"
    assert session_path.read_bytes() == before_session


def test_foreign_owner_is_a_noop_without_mutating_records(tmp_path: Path) -> None:
    from screenshot_tool.live_owned_cleanup import cleanup_owned

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    owner_path = folder / OWNER_RECORD_NAME
    reservation_path = store.reservation_path("Pixel_9_Demos")
    before = (owner_path.read_bytes(), reservation_path.read_bytes())

    result = cleanup_owned(folder, "owner-b", store=store)

    assert result.action == "noop"
    assert (owner_path.read_bytes(), reservation_path.read_bytes()) == before


def test_late_cleanup_does_not_touch_new_owner_on_reused_folder_or_avd(tmp_path: Path) -> None:
    from screenshot_tool.live_owned_cleanup import cleanup_owned

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, owner="owner-b", generation="generation-b")
    owner_path = folder / OWNER_RECORD_NAME
    reservation_path = store.reservation_path("Pixel_9_Demos")
    before = (owner_path.read_bytes(), reservation_path.read_bytes())

    result = cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "noop"
    assert (owner_path.read_bytes(), reservation_path.read_bytes()) == before


def test_legacy_cleanup_refuses_error_reservation_without_mutating_owner_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop
    from screenshot_tool.live_reservations import ReservationState

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False)
    reservation_path = store.reservation_path("Pixel_9_Demos")
    owner_path = folder / OWNER_RECORD_NAME
    before = (reservation_path.read_bytes(), owner_path.read_bytes())
    monkeypatch.setattr(live_owned_stop, "_run_adb", lambda *_args, **_kwargs: pytest.fail("adb called"))

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "failed"
    assert result.reason == "reservation_changed"
    assert (reservation_path.read_bytes(), owner_path.read_bytes()) == before


def test_legacy_cleanup_refuses_recovery_sidecar_without_starting_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    sidecar = folder / "live-recovery.json"
    sidecar.write_text("pending recovery", encoding="utf-8")
    before = (
        sidecar.read_bytes(),
        store.reservation_path("Pixel_9_Demos").read_bytes(),
        (folder / OWNER_RECORD_NAME).read_bytes(),
    )
    monkeypatch.setattr(live_owned_stop, "_run_adb", lambda *_args, **_kwargs: pytest.fail("adb called"))

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "noop"
    assert result.reason == "recovery_in_progress"
    assert before == (
        sidecar.read_bytes(),
        store.reservation_path("Pixel_9_Demos").read_bytes(),
        (folder / OWNER_RECORD_NAME).read_bytes(),
    )


def test_cleanup_releases_all_matching_owner_reservations_in_folder(tmp_path: Path) -> None:
    from screenshot_tool.live_owned_cleanup import cleanup_owned

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.acquire("Pixel_9_Isolated", "owner-a", "generation-extra", folder)

    result = cleanup_owned(folder, "owner-a", store=store)

    assert result.action == "stopped"
    assert store.held_avd("Pixel_9_Demos") is None
    assert store.held_avd("Pixel_9_Isolated") is None


def test_cleanup_can_select_only_the_expected_generation(tmp_path: Path) -> None:
    from screenshot_tool.live_owned_cleanup import cleanup_owned

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.acquire("Pixel_9_Isolated", "owner-a", "generation-extra", folder)

    result = cleanup_owned(folder, "owner-a", store=store, expected_generation="generation-a")

    assert result.action == "stopped"
    assert store.held_avd("Pixel_9_Demos") is None
    assert store.held_avd("Pixel_9_Isolated") is not None


def test_owned_cleanup_stops_session_and_releases_only_after_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    identity = ProcessIdentity(123, 10.0, "owned-process")
    claim_owned(folder, store, server=identity, emulator=ProcessIdentity(456, 11.0, "emulator"), serial="emulator-5554")
    SessionFile(1234, "secret", 123, 5.0).write(folder)
    calls: list[object] = []
    monkeypatch.setattr(
        live_owned_cleanup,
        "observe_process",
        lambda _identity: ProcessObservation(ProcessObservationKind.MATCHING, object()),
    )
    monkeypatch.setattr(
        live_owned_cleanup,
        "stop_reservation_processes",
        lambda _reservation: calls.append(("stop-resources",)) or None,
    )
    monkeypatch.setattr(live_owned_cleanup, "send_line", lambda *args, **_kwargs: calls.append(("stop", args[0])))

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.ok is True
    assert result.action == "stopped"
    assert ("stop", folder) in calls
    assert ("stop-resources",) in calls
    assert store.held_avd("Pixel_9_Demos") is None
    assert OwnedSession.read_owner_record(folder) is None
    assert SessionFile.read(folder) is None


def test_owned_cleanup_does_not_dispatch_or_remove_stale_session_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    server = ProcessIdentity(123, 10.0, "owned-process")
    claim_owned(folder, store, server=server)
    stale_session = SessionFile(1234, "stale-token", 999, 5.0)
    stale_session.write(folder)
    dispatches: list[Path] = []
    monkeypatch.setattr(live_owned_cleanup, "send_line", lambda path, *_a, **_kw: dispatches.append(path))
    monkeypatch.setattr(live_owned_cleanup, "stop_reservation_processes", lambda _reservation: None)

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.ok
    assert dispatches == []
    assert SessionFile.read(folder) == stale_session


def test_repeated_owned_cleanup_is_an_idempotent_noop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from screenshot_tool import live_owned_cleanup, live_owned_stop

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    monkeypatch.setattr(live_owned_stop, "_run_adb", lambda *_args, **_kwargs: pytest.fail("adb called"))

    first = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)
    second = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert first.action == "stopped"
    assert second.action == "noop"
