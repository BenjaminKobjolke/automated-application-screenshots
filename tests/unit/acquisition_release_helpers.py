"""Shared setup for the owned-start acquisition release receipt tests."""

from __future__ import annotations

from pathlib import Path

from live_owned_fakes import claim_owned
from owned_recovery_fakes import FakeDevice, FakeRestore, owned_request

from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_acquisition_types import (
    AcquisitionBinding,
    AcquisitionRecord,
    AcquisitionState,
    OwnedStartRequest,
)
from screenshot_tool.live_owned_recovery import recover_owned
from screenshot_tool.live_ownership import LiveOwner
from screenshot_tool.live_recovery_state import RecoveryBinding
from screenshot_tool.live_recovery_types import ObligationStatus, RestorationProgress
from screenshot_tool.live_reservations import ReservationState, ReservationStore

OWNER = "owner-a"
GENERATION = "generation-a"
AVD = "Pixel_9_Demos"
PACKAGE = "com.example.validation"
DONE = RestorationProgress(
    uninstall_package=ObligationStatus.DONE,
    rotation=ObligationStatus.NOT_REQUESTED,
    network_enabled=ObligationStatus.NOT_REQUESTED,
)
PENDING = DONE.model_copy(update={"uninstall_package": ObligationStatus.PENDING})


def start_request(attempt: str = "attempt-1") -> OwnedStartRequest:
    return OwnedStartRequest(attempt, "app-generation-1", 1, AVD)


def acquired(
    reservations: ReservationStore, folder: Path, *, generation: str = GENERATION,
    attempt_id: str = "attempt-1", serial: str | None = None,
) -> AcquisitionStore:
    """Record an owned-start acquisition the way the receipt start path leaves it."""
    store = AcquisitionStore.for_reservations(reservations)
    binding = AcquisitionBinding.for_folder(OWNER, start_request(attempt_id), folder)
    with store.fence(reservations, OWNER, attempt_id) as attempt:
        attempt.begin(binding, generation)
        attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED, serial=serial)
    return store


def stored(store: AcquisitionStore, folder: Path, attempt_id: str = "attempt-1") -> AcquisitionRecord:
    record = store.replay(OWNER, start_request(attempt_id), folder).record
    assert record is not None
    return record


def error_session(tmp_path: Path) -> tuple[Path, ReservationStore]:
    folder = tmp_path / "session"
    reservations = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, reservations)
    assert reservations.update(AVD, GENERATION, state=ReservationState.ERROR, ready=False)
    return folder, reservations


def recover(folder: Path, reservations: ReservationStore, package: str | None = PACKAGE, **kwargs):
    return recover_owned(
        folder, GENERATION, owned_request(package=package), OWNER, store=reservations,
        device_factory=FakeDevice, restore_factory=FakeRestore,
        stopper=kwargs.pop("stopper", lambda _reservation: None), **kwargs,
    )


def digest(folder: Path, package: str | None = PACKAGE) -> str:
    return RecoveryBinding(LiveOwner.parse(OWNER), GENERATION, folder.resolve(), owned_request(package=package)).digest
