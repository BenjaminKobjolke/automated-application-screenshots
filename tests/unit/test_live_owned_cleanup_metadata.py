"""Tests for owned cleanup when session metadata is matching, stale, corrupt, replaced or interrupted."""

from __future__ import annotations

from pathlib import Path

import pytest
from live_owned_fakes import claim_owned

from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.process_tree import (
    ProcessIdentity,
    ProcessObservation,
    ProcessObservationKind,
)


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
    monkeypatch.setattr(
        live_owned_cleanup, "stop_reservation_processes", lambda _reservation: pytest.fail("processes stopped")
    )

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert result.ok is False
    assert result.action == "failed"
    assert result.reason == "session_metadata_unattributable"
    assert dispatches == []
    assert SessionFile.read(folder) == stale_session
    assert OwnedSession.read_owner_record(folder) is not None
    held = store.held_avd("Pixel_9_Demos")
    assert held is not None
    assert held.state is ReservationState.ERROR


def test_corrupt_session_file_is_refused_before_any_process_is_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, server=ProcessIdentity(123, 10.0, "owned-process"))
    session_path = folder / "live-session.json"
    session_path.write_text("{truncated", encoding="utf-8")
    monkeypatch.setattr(
        live_owned_cleanup, "stop_reservation_processes", lambda _reservation: pytest.fail("processes stopped")
    )

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert (result.action, result.reason) == ("failed", "session_metadata_unattributable")
    assert session_path.read_text(encoding="utf-8") == "{truncated"
    assert OwnedSession.read_owner_record(folder) is not None
    assert store.held_avd("Pixel_9_Demos") is not None


def test_corrupt_session_without_owner_marker_stays_an_untouched_noop(tmp_path: Path) -> None:
    from screenshot_tool.live_owned_cleanup import cleanup_owned

    folder = tmp_path / "session"
    folder.mkdir()
    store = ReservationStore(tmp_path / "reservations")
    assert store.acquire("Pixel_9_Demos", "owner-a", "generation-a", folder)
    session_path = folder / "live-session.json"
    session_path.write_text("{truncated", encoding="utf-8")
    before = store.reservation_path("Pixel_9_Demos").read_bytes()

    result = cleanup_owned(folder, "owner-a", store=store)

    assert (result.action, result.reason) == ("noop", "ordinary_session")
    assert session_path.read_text(encoding="utf-8") == "{truncated"
    assert store.reservation_path("Pixel_9_Demos").read_bytes() == before


def test_session_replaced_while_stopping_keeps_replacement_owner_and_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screenshot_tool import live_owned_cleanup

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, server=ProcessIdentity(123, 10.0, "owned-process"))
    SessionFile(1234, "secret", 123, 5.0).write(folder)
    replacement = SessionFile(1235, "replacement", 456, 5.0)
    monkeypatch.setattr(live_owned_cleanup, "send_line", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        live_owned_cleanup, "stop_reservation_processes", lambda _reservation: replacement.write(folder)
    )

    result = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert (result.action, result.reason) == ("failed", "session_metadata_unattributable")
    assert SessionFile.read(folder) == replacement
    assert OwnedSession.read_owner_record(folder) is not None
    held = store.held_avd("Pixel_9_Demos")
    assert held is not None
    assert held.state is ReservationState.ERROR
    # An ordinary retry cannot bless the uncertain generation; only bound recovery may continue.
    retry = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)
    assert (retry.action, retry.reason) == ("failed", "reservation_changed")
    assert SessionFile.read(folder) == replacement


@pytest.mark.parametrize("interrupted_step", ["metadata_removal", "reservation_release"])
def test_retry_after_interruption_past_the_shutdown_proof_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interrupted_step: str
) -> None:
    from screenshot_tool import live_owned_cleanup
    from screenshot_tool.live_owned_metadata import OwnedMetadataPin

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, server=ProcessIdentity(123, 10.0, "owned-process"))
    SessionFile(1234, "secret", 123, 5.0).write(folder)
    monkeypatch.setattr(live_owned_cleanup, "send_line", lambda *_a, **_kw: None)
    monkeypatch.setattr(live_owned_cleanup, "stop_reservation_processes", lambda _reservation: None)

    def interrupted(*_args: object, **_kwargs: object) -> bool:
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        if interrupted_step == "metadata_removal":
            patched.setattr(OwnedMetadataPin, "remove", interrupted)
        else:
            patched.setattr(store, "release", interrupted)
        with pytest.raises(KeyboardInterrupt):
            live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)
    metadata_left = interrupted_step == "metadata_removal"
    assert (SessionFile.read(folder) is not None) is metadata_left
    assert (OwnedSession.read_owner_record(folder) is not None) is metadata_left
    assert store.held_avd("Pixel_9_Demos") is not None

    retry = live_owned_cleanup.cleanup_owned(folder, "owner-a", store=store)

    assert (retry.action, retry.reason) == ("stopped", "owned_resources_cleaned")
    assert store.held_avd("Pixel_9_Demos") is None
    assert SessionFile.read(folder) is None
    assert OwnedSession.read_owner_record(folder) is None
