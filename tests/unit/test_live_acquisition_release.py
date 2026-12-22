"""Exact-generation release receipts for owned-start acquisitions across store rules and cleanup."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from acquisition_release_helpers import (
    AVD,
    DONE,
    GENERATION,
    OWNER,
    PENDING,
    acquired,
    digest,
    start_request,
    stored,
)
from live_owned_fakes import claim_owned

from screenshot_tool import live_acquisition_release
from screenshot_tool.live_acquisition_store import AcquisitionConflict, AcquisitionStore
from screenshot_tool.live_acquisition_types import (
    AcquisitionState,
    CleanupScope,
    RestorationEvidence,
    acquisition_envelope,
)
from screenshot_tool.live_owned_cleanup import cleanup_owned
from screenshot_tool.live_reservations import ReservationStore

# --- store-level receipt rules -------------------------------------------------------------


def test_release_receipt_requires_exact_generation_and_complete_identical_restoration(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    reservations = ReservationStore(tmp_path / "reservations")
    store = acquired(reservations, folder)
    evidence = RestorationEvidence(digest(folder), DONE)

    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        with pytest.raises(AcquisitionConflict, match="generation_mismatch"):
            attempt.prove_shutdown("generation-b", CleanupScope.UPSTREAM)
        with pytest.raises(AcquisitionConflict, match="restoration_unconfirmed"):
            attempt.prove_shutdown(GENERATION, CleanupScope.RESTORATION)
        with pytest.raises(AcquisitionConflict, match="restoration_unconfirmed"):
            attempt.prove_shutdown(GENERATION, CleanupScope.RESTORATION, RestorationEvidence("d", PENDING))
        with pytest.raises(AcquisitionConflict, match="restoration_unconfirmed"):
            attempt.prove_shutdown(GENERATION, CleanupScope.UPSTREAM, evidence)
        with pytest.raises(AcquisitionConflict, match="state_regression"):
            attempt.record(AcquisitionState.UPSTREAM_RELEASED)
        proven = attempt.prove_shutdown(GENERATION, CleanupScope.RESTORATION, evidence)
        with pytest.raises(AcquisitionConflict, match="cleanup_scope_conflict"):
            attempt.confirm_release(GENERATION, CleanupScope.RESTORATION, RestorationEvidence("other", DONE))
        with pytest.raises(AcquisitionConflict, match="cleanup_scope_conflict"):
            attempt.confirm_release(GENERATION, CleanupScope.UPSTREAM)
        with pytest.raises(AcquisitionConflict, match="state_regression"):
            attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED)
        released = attempt.confirm_release(GENERATION, CleanupScope.RESTORATION, evidence)
        assert attempt.confirm_release(GENERATION, CleanupScope.RESTORATION, evidence) == released

    assert proven.state is AcquisitionState.SHUTDOWN_PROVEN
    assert released.state is AcquisitionState.UPSTREAM_RELEASED
    assert released.serial is None  # a missing serial never blocks an exact-generation receipt
    assert stored(store, folder) == released
    envelope = acquisition_envelope("owned_start_result", OWNER, start_request(), released)
    assert envelope["released"] is True
    assert envelope["restoration_complete"] is True
    assert envelope["restoration"] == {
        "request_digest": evidence.request_digest,
        "progress": {"uninstall_package": "done", "rotation": "not_requested", "network_enabled": "not_requested"},
    }


def test_upstream_receipt_never_claims_restoration_and_proof_is_not_release(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    reservations = ReservationStore(tmp_path / "reservations")
    store = acquired(reservations, folder, serial="emulator-5554")
    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        proven = attempt.prove_shutdown(GENERATION, CleanupScope.UPSTREAM)

    proven_envelope = acquisition_envelope("owned_start_result", OWNER, start_request(), proven)
    assert proven_envelope["state"] == "shutdown_proven"
    assert proven_envelope["released"] is False
    assert proven_envelope["restoration_complete"] is False

    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        released = attempt.confirm_release(GENERATION, CleanupScope.UPSTREAM)
    envelope = acquisition_envelope("owned_start_result", OWNER, start_request(), released)
    assert envelope["released"] is True
    assert envelope["restoration_complete"] is False
    assert envelope["restoration"] is None



# --- compatible owned cleanup ---------------------------------------------------------------


def test_owned_cleanup_records_only_upstream_scope_for_the_exact_generation(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    reservations = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, reservations)
    store = acquired(reservations, folder)
    newer = acquired(reservations, folder, generation="generation-b", attempt_id="attempt-2")

    result = cleanup_owned(folder, OWNER, store=reservations, expected_generation=GENERATION)

    assert result.action == "stopped"
    record = stored(store, folder)
    assert record.state is AcquisitionState.UPSTREAM_RELEASED
    assert record.cleanup_scope is CleanupScope.UPSTREAM
    assert record.restoration is None
    assert stored(newer, folder, "attempt-2").state is AcquisitionState.ACQUIRED_UNRESOLVED


def test_generic_cleanup_noop_never_becomes_a_receipt(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    reservations = ReservationStore(tmp_path / "reservations")
    store = acquired(reservations, folder)

    result = cleanup_owned(folder, OWNER, store=reservations, expected_generation=GENERATION)

    assert (result.action, result.reason) == ("noop", "not_owned")
    assert stored(store, folder).state is AcquisitionState.ACQUIRED_UNRESOLVED


def test_cleanup_interrupted_after_release_is_reconciled_by_the_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "session"
    reservations = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, reservations)
    store = acquired(reservations, folder)
    real = live_acquisition_release.record_release
    lost: list[bool] = []

    def lost_confirmation(*args, released: bool, **kwargs) -> bool:
        if released and not lost:
            lost.append(True)
            return False
        return real(*args, released=released, **kwargs)

    monkeypatch.setattr(live_acquisition_release, "record_release", lost_confirmation)

    interrupted = cleanup_owned(folder, OWNER, store=reservations, expected_generation=GENERATION)
    assert (interrupted.ok, interrupted.reason) == (False, "receipt_unconfirmed")
    assert reservations.held_avd(AVD) is None
    assert stored(store, folder).state is AcquisitionState.SHUTDOWN_PROVEN

    retry = cleanup_owned(folder, OWNER, store=reservations, expected_generation=GENERATION)

    assert (retry.ok, retry.action) == (True, "stopped")
    assert stored(store, folder).state is AcquisitionState.UPSTREAM_RELEASED

    # Once the receipt is persisted, a further retry changes nothing and proves nothing new.
    repeated = cleanup_owned(folder, OWNER, store=reservations, expected_generation=GENERATION)
    assert (repeated.action, repeated.reason) == ("noop", "not_owned")
    assert stored(store, folder).state is AcquisitionState.UPSTREAM_RELEASED


def test_cleanup_retry_never_confirms_while_the_generation_is_still_reserved(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    reservations = ReservationStore(tmp_path / "reservations")
    store = acquired(reservations, folder)
    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        attempt.prove_shutdown(GENERATION, CleanupScope.UPSTREAM)
    assert reservations.acquire(AVD, OWNER, "generation-a", tmp_path / "replacement") is not None

    result = cleanup_owned(folder, OWNER, store=reservations, expected_generation=GENERATION)

    assert result.action == "noop"
    assert stored(store, folder).state is AcquisitionState.SHUTDOWN_PROVEN
    assert json.loads(reservations.reservation_path(AVD).read_text(encoding="utf-8"))["generation"] == GENERATION


def test_cleanup_retry_does_not_confirm_while_session_metadata_remains(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    reservations = ReservationStore(tmp_path / "reservations")
    store = acquired(reservations, folder)
    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        attempt.prove_shutdown(GENERATION, CleanupScope.UPSTREAM)
    (folder / "live-session.json").write_text("{}", encoding="utf-8")

    assert live_acquisition_release.finish_proven_release(
        live_acquisition_release.ReleaseTarget(reservations, OWNER, GENERATION)
    ) is False
    assert stored(store, folder).state is AcquisitionState.SHUTDOWN_PROVEN

    (folder / "live-session.json").unlink()
    assert live_acquisition_release.finish_proven_release(
        live_acquisition_release.ReleaseTarget(reservations, OWNER, GENERATION)
    ) is True


def proven(tmp_path: Path) -> tuple[Path, ReservationStore, live_acquisition_release.ReleaseTarget]:
    folder = tmp_path / "session"
    folder.mkdir()
    reservations = ReservationStore(tmp_path / "reservations")
    store = acquired(reservations, folder)
    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        attempt.prove_shutdown(GENERATION, CleanupScope.UPSTREAM)
    return folder, reservations, live_acquisition_release.ReleaseTarget(reservations, OWNER, GENERATION)


def test_cleanup_retry_does_not_confirm_while_an_owner_marker_remains(tmp_path: Path) -> None:
    folder, reservations, target = proven(tmp_path)
    claim_owned(folder, ReservationStore(tmp_path / "other-reservations"), generation="generation-b")

    assert live_acquisition_release.finish_proven_release(target) is False
    result = cleanup_owned(folder, OWNER, store=reservations, expected_generation=GENERATION)

    assert (result.action, result.reason) == ("noop", "not_owned")
    assert stored(AcquisitionStore.for_reservations(reservations), folder).state is AcquisitionState.SHUTDOWN_PROVEN


def test_cleanup_retry_does_not_confirm_for_a_replaced_folder(tmp_path: Path) -> None:
    folder, _reservations, target = proven(tmp_path)
    folder.rename(tmp_path / "moved-away")
    folder.mkdir()

    assert live_acquisition_release.finish_proven_release(target) is False


def test_fresh_confirmation_is_denied_while_metadata_remains_but_a_confirmed_receipt_replays(
    tmp_path: Path,
) -> None:
    folder, reservations, target = proven(tmp_path)
    session_path = folder / "live-session.json"
    session_path.write_text("{}", encoding="utf-8")

    assert live_acquisition_release.record_release(target, CleanupScope.UPSTREAM, released=True) is False
    assert stored(AcquisitionStore.for_reservations(reservations), folder).state is AcquisitionState.SHUTDOWN_PROVEN

    session_path.unlink()
    assert live_acquisition_release.record_release(target, CleanupScope.UPSTREAM, released=True) is True
    session_path.write_text("{}", encoding="utf-8")  # a later ordinary session never revokes the receipt
    assert live_acquisition_release.record_release(target, CleanupScope.UPSTREAM, released=True) is True
