"""Lock-order, reservation and cleanup-receipt tests for owned-start acquisition fences."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from acquisition_store_helpers import GENERATION, OWNER, start_request

from screenshot_tool.file_lock import file_lock
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_acquisition_types import (
    AcquisitionBinding,
    AcquisitionState,
    CleanupScope,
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


def test_fence_holds_lifecycle_lock_before_attempt_lock(
    store: AcquisitionStore, reservations: ReservationStore
) -> None:
    entered = threading.Event()
    release = threading.Event()

    def hold() -> None:
        with store.fence(reservations, OWNER, "attempt-1"):
            entered.set()
            release.wait(5)

    worker = threading.Thread(target=hold)
    worker.start()
    try:
        assert entered.wait(5)
        with pytest.raises(TimeoutError), reservations.owned_cleanup_lock(timeout=0.1):
            pass
    finally:
        release.set()
        worker.join(5)
    with reservations.owned_cleanup_lock(timeout=0.1):
        pass


def test_fence_waits_for_lifecycle_lock_before_attempt_lock(
    store: AcquisitionStore, reservations: ReservationStore
) -> None:
    with (
        reservations.owned_cleanup_lock(),
        pytest.raises(TimeoutError),
        store.fence(reservations, OWNER, "attempt-1", timeout=0.1),
    ):
        pass
    # The lifecycle lock was never obtained, so the attempt lock stayed free.
    with file_lock(store.attempt_lock_path(OWNER, "attempt-1"), timeout=0.1):
        pass


def test_fence_refuses_reentry_instead_of_deadlocking(
    store: AcquisitionStore, reservations: ReservationStore
) -> None:
    with (
        store.fence(reservations, OWNER, "attempt-1"),
        pytest.raises(RuntimeError, match="lifecycle_lock_reentry"),
        store.fence(reservations, OWNER, "attempt-2"),
    ):
        pass
    with store.fence(reservations, OWNER, "attempt-2"):
        pass


def test_avd_reservation_is_acquired_inside_the_fence(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path
) -> None:
    binding = AcquisitionBinding.for_folder(OWNER, start_request(), folder)
    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        attempt.begin(binding, GENERATION)
        reservation = reservations.acquire("Pixel_9_Demos", OWNER, GENERATION, folder)
        assert reservation is not None
        assert reservations.update("Pixel_9_Demos", GENERATION, serial="emulator-5554")
        attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED, serial="emulator-5554")

    assert store.replay(OWNER, start_request(), folder).state is AcquisitionState.ACQUIRED_UNRESOLVED


def test_cleanup_receipt_requires_exact_generation_and_confirmed_scope(
    store: AcquisitionStore, reservations: ReservationStore, folder: Path
) -> None:
    from screenshot_tool.live_acquisition_types import RestorationEvidence
    from screenshot_tool.live_recovery_types import ObligationStatus, RestorationProgress

    done = RestorationProgress(
        uninstall_package=ObligationStatus.DONE,
        rotation=ObligationStatus.NOT_REQUESTED,
        network_enabled=ObligationStatus.NOT_REQUESTED,
    )
    pending = done.model_copy(update={"rotation": ObligationStatus.PENDING})
    binding = AcquisitionBinding.for_folder(OWNER, start_request(), folder)
    with store.fence(reservations, OWNER, "attempt-1") as attempt:
        attempt.begin(binding, GENERATION)
        attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED)
        with pytest.raises(ValueError, match="generation_mismatch"):
            attempt.confirm_release("other-generation", CleanupScope.UPSTREAM)
        with pytest.raises(ValueError, match="restoration_unconfirmed"):
            attempt.confirm_release(GENERATION, CleanupScope.RESTORATION, RestorationEvidence("digest", pending))
        receipt = attempt.confirm_release(
            GENERATION, CleanupScope.RESTORATION, RestorationEvidence("digest", done)
        )

    replayed = store.replay(OWNER, start_request(), folder).record
    assert replayed == receipt
    assert replayed is not None
    assert replayed.state is AcquisitionState.UPSTREAM_RELEASED
    assert replayed.cleanup_scope is CleanupScope.RESTORATION
    assert replayed.restoration == RestorationEvidence("digest", done)
