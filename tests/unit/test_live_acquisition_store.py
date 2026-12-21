"""Strict request, durable record and replay tests for owned-start acquisitions."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from acquisition_store_helpers import GENERATION, OWNER, begin_attempt, raw_fields, start_request

from screenshot_tool.live_acquisition_store import (
    AcquisitionConflict,
    AcquisitionCorrupt,
    AcquisitionStore,
)
from screenshot_tool.live_acquisition_types import (
    AcquisitionBinding,
    AcquisitionState,
    CleanupScope,
    OwnedStartRequest,
)
from screenshot_tool.live_reservations import ReservationStore


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "session"
    path.mkdir()
    return path


@pytest.fixture
def reservations(tmp_path: Path) -> ReservationStore:
    return ReservationStore(tmp_path / "reservations")


@pytest.fixture
def store(reservations: ReservationStore) -> AcquisitionStore:
    return AcquisitionStore.for_reservations(reservations)


@pytest.mark.parametrize("updates", [
    {"extra": True},
    {"slot": "1"},
    {"slot": 0},
    {"slot": True},
    {"schema_version": True},
    {"schema_version": 2},
    {"attempt_id": ""},
    {"attempt_id": 7},
    {"app_generation": "bad generation"},
    {"expected_avd": None},
])
def test_request_rejects_extra_and_invalid_fields(updates: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        start_request(**updates)


def test_request_rejects_oversized_input() -> None:
    with pytest.raises(ValueError, match="request_too_large"):
        OwnedStartRequest.from_json(b" " * 16_385)


def test_request_rejects_missing_field() -> None:
    raw = json.dumps({"schema_version": 1, "attempt_id": "attempt-1"}).encode()
    with pytest.raises(ValueError, match="invalid_request_fields"):
        OwnedStartRequest.from_json(raw)


def test_request_rejects_duplicate_keys() -> None:
    raw = json.dumps(raw_fields())[:-1] + ', "slot": 2}'
    with pytest.raises(ValueError, match="duplicate_request_key"):
        OwnedStartRequest.from_json(raw.encode())


def test_store_lives_under_reservation_store_outside_session(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path
) -> None:
    begin_attempt(store, reservations, folder)

    assert store.directory.parent == reservations.directory
    assert list(store.directory.glob("acquisition-*.json"))
    assert not list(folder.iterdir())


def test_intent_persists_generation_and_identical_retry_replays(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path
) -> None:
    first = begin_attempt(store, reservations, folder)
    retry = begin_attempt(store, reservations, folder, generation="another-random-generation")
    replay = store.replay(OWNER, start_request(), folder)

    assert first.state is AcquisitionState.INTENT
    assert first.upstream_generation == GENERATION
    assert retry == first
    assert replay.record == first
    assert replay.state is AcquisitionState.INTENT


@pytest.mark.parametrize("updates", [
    {"app_generation": "other-generation"},
    {"slot": 2},
    {"expected_avd": "Other_Avd"},
])
def test_conflicting_app_tuple_or_avd_is_refused(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path,
    updates: dict[str, object],
) -> None:
    begin_attempt(store, reservations, folder)

    with pytest.raises(AcquisitionConflict, match="attempt_binding_conflict"):
        begin_attempt(store, reservations, folder, start_request(**updates))
    with pytest.raises(AcquisitionConflict, match="attempt_binding_conflict"):
        store.replay(OWNER, start_request(**updates), folder)


def test_other_owner_sees_unknown_not_the_original_attempt(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path
) -> None:
    begin_attempt(store, reservations, folder)

    assert store.replay("owner-b", start_request(), folder).state is AcquisitionState.UNKNOWN


def test_missing_record_is_unknown(store: AcquisitionStore, folder: Path) -> None:
    reply = store.replay(OWNER, start_request(), folder)

    assert reply.state is AcquisitionState.UNKNOWN
    assert reply.record is None


def test_replaced_folder_is_refused_on_begin_and_replay(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path, tmp_path: Path
) -> None:
    begin_attempt(store, reservations, folder)
    folder.rename(tmp_path / "old-session")
    folder.mkdir()

    with pytest.raises(AcquisitionConflict, match="folder_instance_conflict"):
        store.replay(OWNER, start_request(), folder)
    with pytest.raises(AcquisitionConflict, match="folder_instance_conflict"):
        begin_attempt(store, reservations, folder)


def test_evidence_survives_folder_retirement(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path
) -> None:
    record = begin_attempt(store, reservations, folder)
    folder.rmdir()

    assert store.replay(OWNER, start_request(), folder).record == record


def test_unreadable_or_non_directory_folder_is_refused(tmp_path: Path) -> None:
    file_path = tmp_path / "file"
    file_path.write_text("x", encoding="utf-8")

    with pytest.raises(ValueError, match="unsupported_folder_identity"):
        AcquisitionBinding.for_folder(OWNER, start_request(), file_path)
    with pytest.raises(ValueError, match="unreadable_folder_identity"):
        AcquisitionBinding.for_folder(OWNER, start_request(), tmp_path / "missing")


def test_progress_is_monotonic_and_write_once(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path
) -> None:
    begin_attempt(store, reservations, folder)
    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        acquired = attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED, serial="emulator-5554")
        with pytest.raises(AcquisitionConflict, match="serial_conflict"):
            attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED, serial="emulator-5556")
        with pytest.raises(AcquisitionConflict, match="state_regression"):
            attempt.record(AcquisitionState.NO_ACQUISITION)
        released = attempt.confirm_release(GENERATION, CleanupScope.UPSTREAM)
        with pytest.raises(AcquisitionConflict, match="state_regression"):
            attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED)

    assert acquired.binding == released.binding
    assert released.upstream_generation == GENERATION
    assert released.serial == "emulator-5554"
    assert store.replay(OWNER, start_request(), folder).record == released


def test_record_without_intent_is_refused(
    store: AcquisitionStore, reservations: ReservationStore
) -> None:
    with (
        store.fence(reservations, OWNER, "attempt-1") as attempt,
        pytest.raises(AcquisitionConflict, match="attempt_not_recorded"),
    ):
        attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED)


def test_interrupted_write_keeps_previous_unresolved_record(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intent = begin_attempt(store, reservations, folder)

    def interrupted(*_args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", interrupted)
    with store.fence(reservations, OWNER, "attempt-1") as attempt, pytest.raises(KeyboardInterrupt):
        attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED, serial="emulator-5554")
    monkeypatch.undo()

    reply = store.replay(OWNER, start_request(), folder)
    assert reply.record == intent
    assert reply.state is AcquisitionState.INTENT
    assert not list(store.directory.glob("*.tmp"))


def test_interrupted_first_write_reports_unknown(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os, "replace", lambda *_args: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        begin_attempt(store, reservations, folder)
    monkeypatch.undo()

    assert store.replay(OWNER, start_request(), folder).state is AcquisitionState.UNKNOWN


@pytest.mark.parametrize("content", ["", "{", "[]", '{"schema_version": 1}', '{"schema_version": 9}'])
def test_corrupt_record_fails_closed(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path, content: str
) -> None:
    begin_attempt(store, reservations, folder)
    (record_path,) = store.directory.glob("acquisition-*.json")
    record_path.write_text(content, encoding="utf-8")

    with pytest.raises(AcquisitionCorrupt):
        store.replay(OWNER, start_request(), folder)
    with pytest.raises(AcquisitionCorrupt):
        begin_attempt(store, reservations, folder)


