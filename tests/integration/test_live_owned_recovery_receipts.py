"""Subprocess coverage binding owned recovery to the original owned-start acquisition record."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from android_fake_helpers import install_fake_android
from live_recovery_helpers import (
    AVD,
    GENERATION,
    OWNER,
    hold_reservation_lock,
    owned_error_session,
    recover,
    request_file,
    stop_owned,
    wait_for_path,
)

from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_acquisition_types import (
    AcquisitionBinding,
    AcquisitionRecord,
    AcquisitionState,
    CleanupScope,
    OwnedStartRequest,
)
from screenshot_tool.live_ownership import OWNER_RECORD_NAME
from screenshot_tool.live_reservations import ReservationStore

START_REQUEST = OwnedStartRequest("attempt-1", "app-generation-1", 1, AVD)


@pytest.fixture
def request_fixture(request):
    """Pass pytest cleanup registration into the fake SDK installer."""
    return request


def _acquired(reservations: ReservationStore, folder: Path) -> AcquisitionStore:
    store = AcquisitionStore.for_reservations(reservations)
    with store.fence(reservations, OWNER, START_REQUEST.attempt_id) as attempt:
        attempt.begin(AcquisitionBinding.for_folder(OWNER, START_REQUEST, folder), GENERATION)
        attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED)
    return store


def _stored(store: AcquisitionStore, folder: Path) -> AcquisitionRecord:
    record = store.replay(OWNER, START_REQUEST, folder).record
    assert record is not None
    return record


def test_recovery_issues_a_restoration_receipt_for_the_original_acquisition(
    tmp_path, monkeypatch, request_fixture
):
    install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    store = _acquired(reservations, folder)
    request = request_file(tmp_path, all_null=True)

    first = recover(folder, request)
    retry = recover(folder, request)

    assert first.returncode == 0, first.stdout + first.stderr
    assert json.loads(retry.stdout)["reason"] == "already_recovered"
    record = _stored(store, folder)
    assert record.state is AcquisitionState.UPSTREAM_RELEASED
    assert record.cleanup_scope is CleanupScope.RESTORATION
    assert record.restoration is not None
    assert record.restoration.request_digest == json.loads(first.stdout)["request_digest"]
    assert reservations.held_avd(AVD) is None


def test_receipt_interruption_keeps_the_reservation_until_a_retry_confirms_it(
    tmp_path, monkeypatch, request_fixture
):
    install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    store = _acquired(reservations, folder)
    request = request_file(tmp_path, all_null=True)
    record_lock = next(store.directory.glob("acquisition-*.json")).with_suffix(".lock")
    holder, ready, release = hold_reservation_lock(tmp_path, record_lock)
    try:
        wait_for_path(ready)
        blocked = recover(folder, request)
    finally:
        release.touch()
        holder.communicate(timeout=30)

    reply = json.loads(blocked.stdout)
    assert blocked.returncode == 1, blocked.stdout + blocked.stderr
    assert (reply["reason"], reply["released"]) == ("receipt_unconfirmed", False)
    assert (folder / OWNER_RECORD_NAME).exists()
    assert reservations.held_avd(AVD) is not None
    assert _stored(store, folder).state is AcquisitionState.ACQUIRED_UNRESOLVED

    retry = recover(folder, request)

    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert json.loads(retry.stdout)["released"] is True
    assert reservations.held_avd(AVD) is None
    assert _stored(store, folder).state is AcquisitionState.UPSTREAM_RELEASED


def test_stale_receipt_cannot_release_a_newer_acquisition_of_the_same_avd(
    tmp_path, monkeypatch, request_fixture
):
    install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    store = _acquired(reservations, folder)
    request = request_file(tmp_path, all_null=True)
    assert recover(folder, request).returncode == 0
    newer = tmp_path / "newer-session"
    assert reservations.acquire(AVD, OWNER, "recovery-generation-b", newer) is not None

    stale_stop = stop_owned(folder, generation=GENERATION)
    stale_recovery = recover(folder, request)

    # The compatible stop refuses or no-ops; it never stops the newer generation.
    assert json.loads(stale_stop.stdout)["action"] in {"noop", "failed"}, stale_stop.stdout
    assert json.loads(stale_recovery.stdout)["reason"] == "stale_generation"
    assert reservations.held_avd(AVD).generation == "recovery-generation-b"
    assert _stored(store, folder).state is AcquisitionState.UPSTREAM_RELEASED
