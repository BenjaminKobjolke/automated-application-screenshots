"""Coordinate generation-fenced restoration and shutdown of an owned AVD."""

from __future__ import annotations

import os
from pathlib import Path

from screenshot_tool import live_acquisition_release
from screenshot_tool.live_acquisition_release import ReleaseTarget
from screenshot_tool.live_acquisition_store import REASON_SCOPE_CONFLICT
from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_owned_stop import stop_reservation_processes
from screenshot_tool.live_ownership import LiveOwner, OwnedSession
from screenshot_tool.live_recovery_attempt import (
    DeviceFactory,
    RecoveryAttempt,
    RestoreFactory,
    Stopper,
    run_attempt,
)
from screenshot_tool.live_recovery_device import RecoveryDevice
from screenshot_tool.live_recovery_outcome import (
    RecoveryResult,
    finish_receipt,
    has_matching_receipt,
    receipt_unconfirmed,
    record_acquisition_release,
    reservation_matches,
    result,
)
from screenshot_tool.live_recovery_restore import RestorationExecutor
from screenshot_tool.live_recovery_state import (
    RecoveryBinding,
    RecoveryRead,
    RecoveryReadStatus,
    RecoveryRecord,
)
from screenshot_tool.live_recovery_store import RecoveryStore
from screenshot_tool.live_recovery_types import (
    RECOVERY_ATTEMPT_SECONDS,
    RECOVERY_LOCK_SECONDS,
    RECOVERY_SHUTDOWN_RESERVE_SECONDS,
    RecoveryAction,
    RecoveryReason,
    RecoveryRequest,
    RestorationProgress,
)
from screenshot_tool.live_reservations import AvdReservation, ReservationState, ReservationStore

__all__ = ["RecoveryResult", "recover_owned"]


def recover_owned(
    folder: str | Path,
    expected_generation: str,
    request: RecoveryRequest,
    owner: str | None,
    *,
    store: ReservationStore | None = None,
    device_factory: DeviceFactory = RecoveryDevice,
    restore_factory: RestoreFactory = RestorationExecutor,
    stopper: Stopper = stop_reservation_processes,
) -> RecoveryResult:
    """Serialize recovery with legacy cleanup for the whole resource lifecycle."""
    reservations = store or ReservationStore()
    wait_timeout = (
        RECOVERY_ATTEMPT_SECONDS
        + RECOVERY_SHUTDOWN_RESERVE_SECONDS
        + RECOVERY_LOCK_SECONDS
    )
    with reservations.owned_cleanup_lock(timeout=wait_timeout):
        return _recover_owned_locked(
            folder,
            expected_generation,
            request,
            owner,
            store=reservations,
            device_factory=device_factory,
            restore_factory=restore_factory,
            stopper=stopper,
        )


def _recover_owned_locked(
    folder: str | Path,
    expected_generation: str,
    request: RecoveryRequest,
    owner: str | None,
    *,
    store: ReservationStore,
    device_factory: DeviceFactory,
    restore_factory: RestoreFactory,
    stopper: Stopper,
) -> RecoveryResult:
    """Recover exactly one error reservation while preserving its retry evidence."""
    directory = Path(folder).expanduser().resolve()
    caller = _parse_caller(owner)
    if isinstance(caller, RecoveryResult):
        return caller
    if not expected_generation:
        return _refused(RecoveryReason.INVALID_REQUEST, 2)
    if not directory.is_dir():
        return _refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    binding = RecoveryBinding(caller, expected_generation, directory, request)
    acquisition = live_acquisition_release.binding_refusal(
        ReleaseTarget(store, caller.value, expected_generation), directory, request.avd, binding.digest
    )
    if acquisition is not None:
        reason = RecoveryReason.REQUEST_MISMATCH if acquisition == REASON_SCOPE_CONFLICT else None
        return _refused(reason or RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    recovery_store = RecoveryStore(directory)
    existing_sidecar = recovery_store.read()
    owner_record = OwnedSession.read_owner_record(directory)
    if owner_record is None:
        return _recover_without_owner_record(store, recovery_store, existing_sidecar, binding)
    refusal = _owner_record_refusal(owner_record, binding)
    if refusal is not None:
        return refusal
    current = store.held_avd(request.avd)
    if current is None:
        return _already_recovered_or_unverifiable(store, existing_sidecar, binding)
    refusal = _held_reservation_refusal(current, existing_sidecar, binding)
    if refusal is not None:
        return refusal
    record = _prepare_sidecar(store, recovery_store, binding, current)
    if isinstance(record, RecoveryResult):
        return record
    attempt = RecoveryAttempt(
        binding, store, recovery_store, current, record, device_factory, restore_factory, stopper,
        environment=dict(os.environ),
    )
    return run_attempt(attempt)


def _parse_caller(owner: str | None) -> LiveOwner | RecoveryResult:
    try:
        caller = LiveOwner.parse(owner) if owner is not None else None
    except (TypeError, ValueError):
        return _refused(RecoveryReason.INVALID_OWNER)
    if caller is None:
        return _refused(RecoveryReason.MISSING_OWNER)
    return caller


def _refused(reason: RecoveryReason, exit_code: int = 4) -> RecoveryResult:
    return result(reason, RecoveryAction.REFUSED, exit_code)


def _already_recovered(
    store: ReservationStore, binding: RecoveryBinding, progress: RestorationProgress
) -> RecoveryResult:
    """Reconcile a release interrupted before its acquisition receipt, then report it."""
    if not record_acquisition_release(store, binding, progress, released=True):
        return receipt_unconfirmed(binding, progress, released=True)
    return result(
        RecoveryReason.ALREADY_RECOVERED,
        RecoveryAction.NOOP,
        0,
        binding=binding,
        progress=progress,
        released=True,
        complete=True,
    )


def _fenced_for(current: AvdReservation, binding: RecoveryBinding) -> bool:
    """Whether a reservation is already fenced by this exact recovery request."""
    return current.state is ReservationState.STOPPING and current.recovery_digest == binding.digest


def _recover_without_owner_record(
    store: ReservationStore,
    recovery_store: RecoveryStore,
    existing_sidecar: RecoveryRead,
    binding: RecoveryBinding,
) -> RecoveryResult:
    """Only a receipted retry may continue once the owner record is gone."""
    record = existing_sidecar.record
    if record is not None and has_matching_receipt(existing_sidecar, binding):
        current = store.held_avd(binding.request.avd)
        if current is None:
            return _already_recovered(store, binding, record.progress)
        if reservation_matches(current, binding) and _fenced_for(current, binding):
            return finish_receipt(store, recovery_store, binding, record.progress)
        return _refused(RecoveryReason.STALE_GENERATION)
    if (binding.folder / "live-owner.json").exists():
        return _refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    if SessionFile.read(binding.folder) is not None:
        return _refused(RecoveryReason.ORDINARY_SESSION)
    return _refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)


def _owner_record_refusal(owner_record: OwnedSession, binding: RecoveryBinding) -> RecoveryResult | None:
    if owner_record.owner != binding.owner.value:
        return _refused(RecoveryReason.NOT_OWNER)
    if owner_record.generation != binding.expected_generation:
        return _refused(RecoveryReason.STALE_GENERATION)
    if owner_record.avd != binding.request.avd or owner_record.folder.resolve() != binding.folder:
        return _refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    return None


def _already_recovered_or_unverifiable(
    store: ReservationStore, existing_sidecar: RecoveryRead, binding: RecoveryBinding
) -> RecoveryResult:
    record = existing_sidecar.record
    if record is not None and has_matching_receipt(existing_sidecar, binding):
        return _already_recovered(store, binding, record.progress)
    return _refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)


def _held_reservation_refusal(
    current: AvdReservation, existing_sidecar: RecoveryRead, binding: RecoveryBinding
) -> RecoveryResult | None:
    if not reservation_matches(current, binding):
        return _refused(RecoveryReason.STALE_GENERATION)
    if _request_changed(existing_sidecar, binding):
        return _refused(RecoveryReason.REQUEST_MISMATCH)
    if current.state is not ReservationState.ERROR and not _fenced_for(current, binding):
        return _refused(RecoveryReason.ORDINARY_SESSION)
    return None


def _request_changed(existing_sidecar: RecoveryRead, binding: RecoveryBinding) -> bool:
    """Whether this caller's own valid sidecar holds a different restoration request."""
    record = existing_sidecar.record
    if existing_sidecar.status is not RecoveryReadStatus.VALID or record is None:
        return False
    return (
        record.owner == binding.owner.value
        and record.expected_generation == binding.expected_generation
        and record.folder == str(binding.folder)
        and record.request != binding.request
    )


def _prepare_sidecar(
    store: ReservationStore,
    recovery_store: RecoveryStore,
    binding: RecoveryBinding,
    current: AvdReservation,
) -> RecoveryRecord | RecoveryResult:
    """Persist the request and original resources, then claim the reservation for recovery."""
    sidecar = recovery_store.begin(binding)
    if sidecar.status is RecoveryReadStatus.MISMATCH:
        return _refused(RecoveryReason.REQUEST_MISMATCH)
    if sidecar.status is not RecoveryReadStatus.MATCH or sidecar.record is None:
        return _refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    if sidecar.record.completion_receipt:
        if not _fenced_for(current, binding):
            return _refused(RecoveryReason.STALE_GENERATION)
        return finish_receipt(store, recovery_store, binding, sidecar.record.progress)
    saved = recovery_store.save_progress(
        binding,
        sidecar.record.progress,
        server=current.server,
        emulator=current.emulator,
        serial=current.serial,
    )
    if saved.status is not RecoveryReadStatus.MATCH or saved.record is None:
        return _refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    if not store.claim_recovery(binding):
        return _refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    return saved.record
