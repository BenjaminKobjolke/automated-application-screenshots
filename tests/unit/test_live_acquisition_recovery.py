"""Owned recovery confirms release receipts on the original owned-start acquisition."""

from __future__ import annotations

from pathlib import Path

import pytest
from acquisition_release_helpers import (
    AVD,
    DONE,
    GENERATION,
    OWNER,
    acquired,
    digest,
    error_session,
    recover,
    start_request,
    stored,
)

from screenshot_tool import live_acquisition_release
from screenshot_tool.file_lock import file_lock
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_acquisition_types import (
    AcquisitionBinding,
    AcquisitionState,
    CleanupScope,
    RestorationEvidence,
)
from screenshot_tool.live_ownership import OWNER_RECORD_NAME
from screenshot_tool.live_reservations import ReservationState

pytestmark = pytest.mark.usefixtures("stub_android_sdk")

# --- recovery bound to the original acquisition ---------------------------------------------


def test_recovery_confirms_restoration_scope_on_the_original_acquisition_and_retry_is_stable(
    tmp_path: Path
) -> None:
    folder, reservations = error_session(tmp_path)
    store = acquired(reservations, folder)

    first = recover(folder, reservations)
    retry = recover(folder, reservations)

    assert first.exit_code == 0 and first.reply.released and first.reply.restoration_complete
    assert retry.exit_code == 0 and retry.reply.reason.value == "already_recovered"
    record = stored(store, folder)
    assert record.state is AcquisitionState.UPSTREAM_RELEASED
    assert record.cleanup_scope is CleanupScope.RESTORATION
    assert record.restoration == RestorationEvidence(digest(folder), DONE)


def test_recovery_without_acquisition_record_keeps_recovery_v1_behavior(tmp_path: Path) -> None:
    folder, reservations = error_session(tmp_path)

    result = recover(folder, reservations)

    assert result.exit_code == 0
    assert result.reply.reason.value == "owned_resources_cleaned"
    assert not AcquisitionStore.for_reservations(reservations).directory.exists()


def test_changed_restoration_request_cannot_rewrite_the_receipt(tmp_path: Path) -> None:
    folder, reservations = error_session(tmp_path)
    store = acquired(reservations, folder)
    assert recover(folder, reservations).exit_code == 0
    before = stored(store, folder)

    changed = recover(folder, reservations, package=None)

    assert changed.exit_code == 4
    assert changed.reply.reason.value == "request_mismatch"
    assert stored(store, folder) == before


def test_replaced_folder_instance_refuses_recovery_before_any_effect(tmp_path: Path) -> None:
    folder, reservations = error_session(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    store = AcquisitionStore.for_reservations(reservations)
    binding = AcquisitionBinding.for_folder(OWNER, start_request(), other)
    # Same canonical path, different directory instance: the session folder was replaced.
    replaced = AcquisitionBinding(OWNER, binding.request, type(binding.folder)(str(folder.resolve()), 1, 999_999))
    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        attempt.begin(replaced, GENERATION)
        attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED)
    stops: list[object] = []

    result = recover(folder, reservations, stopper=lambda reservation: stops.append(reservation) or None)

    assert result.exit_code == 4
    assert result.reply.reason.value == "ownership_unverifiable"
    assert stops == []
    assert reservations.held_avd(AVD).state is ReservationState.ERROR
    assert (folder / OWNER_RECORD_NAME).exists()


def test_corrupt_acquisition_evidence_fails_closed(tmp_path: Path) -> None:
    folder, reservations = error_session(tmp_path)
    store = AcquisitionStore.for_reservations(reservations)
    store.directory.mkdir(parents=True)
    (store.directory / "acquisition-corrupt.json").write_text("{", encoding="utf-8")

    result = recover(folder, reservations)

    assert result.exit_code == 4
    assert result.reply.reason.value == "ownership_unverifiable"
    assert reservations.held_avd(AVD) is not None


def test_unpersisted_shutdown_proof_keeps_metadata_and_reservation_for_retry(
    tmp_path: Path
) -> None:
    folder, reservations = error_session(tmp_path)
    store = acquired(reservations, folder)
    record_path = next(store.directory.glob("acquisition-*.json"))

    with file_lock(record_path.with_suffix(".lock"), timeout=5):
        blocked = recover(folder, reservations)

    assert blocked.exit_code == 1
    assert blocked.reply.reason.value == "receipt_unconfirmed"
    assert blocked.reply.released is False
    assert (folder / OWNER_RECORD_NAME).exists()
    assert reservations.held_avd(AVD) is not None
    assert stored(store, folder).state is AcquisitionState.ACQUIRED_UNRESOLVED

    retry = recover(folder, reservations)

    assert retry.exit_code == 0 and retry.reply.released
    assert stored(store, folder).state is AcquisitionState.UPSTREAM_RELEASED


def test_interruption_after_release_is_reconciled_by_the_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, reservations = error_session(tmp_path)
    store = acquired(reservations, folder)
    real = live_acquisition_release.record_release
    calls: list[bool] = []

    def lost_confirmation(*args, released: bool, **kwargs) -> bool:
        calls.append(released)
        if released and calls.count(True) == 1:
            return False
        return real(*args, released=released, **kwargs)

    monkeypatch.setattr(live_acquisition_release, "record_release", lost_confirmation)

    interrupted = recover(folder, reservations)

    assert interrupted.exit_code == 1
    assert interrupted.reply.reason.value == "receipt_unconfirmed"
    assert interrupted.reply.released is True
    assert reservations.held_avd(AVD) is None
    assert stored(store, folder).state is AcquisitionState.SHUTDOWN_PROVEN

    retry = recover(folder, reservations)

    assert retry.exit_code == 0
    assert retry.reply.reason.value == "already_recovered"
    assert stored(store, folder).state is AcquisitionState.UPSTREAM_RELEASED
