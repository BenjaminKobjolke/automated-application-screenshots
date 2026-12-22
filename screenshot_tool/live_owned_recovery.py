"""Coordinate generation-fenced restoration and shutdown of an owned AVD."""

from __future__ import annotations

import os
from pathlib import Path

from screenshot_tool import live_acquisition_release
from screenshot_tool.live_acquisition_records import REASON_SCOPE_CONFLICT
from screenshot_tool.live_acquisition_release import ReleaseTarget
from screenshot_tool.live_owned_stop import stop_reservation_processes
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_recovery_attempt import (
    DeviceFactory,
    RecoveryAttempt,
    RestoreFactory,
    Stopper,
    run_attempt,
)
from screenshot_tool.live_recovery_device import RecoveryDevice
from screenshot_tool.live_recovery_eligibility import (
    already_recovered_or_unverifiable,
    fenced_for,
    held_reservation_refusal,
    owner_record_refusal,
    parse_caller,
    recover_without_owner_record,
    refused,
)
from screenshot_tool.live_recovery_outcome import RecoveryResult, finish_receipt
from screenshot_tool.live_recovery_restore import RestorationExecutor
from screenshot_tool.live_recovery_state import (
    RecoveryBinding,
    RecoveryReadStatus,
    RecoveryRecord,
)
from screenshot_tool.live_recovery_store import RecoveryStore
from screenshot_tool.live_recovery_types import (
    RECOVERY_ATTEMPT_SECONDS,
    RECOVERY_LOCK_SECONDS,
    RECOVERY_SHUTDOWN_RESERVE_SECONDS,
    RecoveryReason,
    RecoveryRequest,
)
from screenshot_tool.live_reservations import AvdReservation, ReservationStore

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
    caller = parse_caller(owner)
    if isinstance(caller, RecoveryResult):
        return caller
    if not expected_generation:
        return refused(RecoveryReason.INVALID_REQUEST, 2)
    if not directory.is_dir():
        return refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    binding = RecoveryBinding(caller, expected_generation, directory, request)
    acquisition = live_acquisition_release.binding_refusal(
        ReleaseTarget(store, caller.value, expected_generation), directory, request.avd, binding.digest
    )
    if acquisition is not None:
        reason = RecoveryReason.REQUEST_MISMATCH if acquisition == REASON_SCOPE_CONFLICT else None
        return refused(reason or RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    recovery_store = RecoveryStore(directory)
    existing_sidecar = recovery_store.read()
    owner_record = OwnedSession.read_owner_record(directory)
    if owner_record is None:
        return recover_without_owner_record(store, recovery_store, existing_sidecar, binding)
    refusal = owner_record_refusal(owner_record, binding)
    if refusal is not None:
        return refusal
    current = store.held_avd(request.avd)
    if current is None:
        return already_recovered_or_unverifiable(store, existing_sidecar, binding)
    refusal = held_reservation_refusal(current, existing_sidecar, binding)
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


def _prepare_sidecar(
    store: ReservationStore,
    recovery_store: RecoveryStore,
    binding: RecoveryBinding,
    current: AvdReservation,
) -> RecoveryRecord | RecoveryResult:
    """Persist the request and original resources, then claim the reservation for recovery."""
    sidecar = recovery_store.begin(binding)
    if sidecar.status is RecoveryReadStatus.MISMATCH:
        return refused(RecoveryReason.REQUEST_MISMATCH)
    if sidecar.status is not RecoveryReadStatus.MATCH or sidecar.record is None:
        return refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    if sidecar.record.completion_receipt:
        if not fenced_for(current, binding):
            return refused(RecoveryReason.STALE_GENERATION)
        return finish_receipt(store, recovery_store, binding, sidecar.record.progress)
    saved = recovery_store.save_progress(
        binding,
        sidecar.record.progress,
        server=current.server,
        server_launcher=current.launcher,
        emulator=current.emulator,
        serial=current.serial,
    )
    if saved.status is not RecoveryReadStatus.MATCH or saved.record is None:
        return refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    if not store.claim_recovery(binding):
        return refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    return saved.record
