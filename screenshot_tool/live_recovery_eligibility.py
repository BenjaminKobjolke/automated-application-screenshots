"""Decide whether an owned recovery request may run, is refused or already finished."""

from __future__ import annotations

from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_ownership import LiveOwner, OwnedSession
from screenshot_tool.live_recovery_outcome import (
    RecoveryResult,
    finish_receipt,
    has_matching_receipt,
    receipt_unconfirmed,
    record_acquisition_release,
    reservation_matches,
    result,
)
from screenshot_tool.live_recovery_state import RecoveryBinding, RecoveryRead, RecoveryReadStatus
from screenshot_tool.live_recovery_store import RecoveryStore
from screenshot_tool.live_recovery_types import RecoveryAction, RecoveryReason, RestorationProgress
from screenshot_tool.live_reservations import AvdReservation, ReservationState, ReservationStore


def refused(reason: RecoveryReason, exit_code: int = 4) -> RecoveryResult:
    return result(reason, RecoveryAction.REFUSED, exit_code)


def parse_caller(owner: str | None) -> LiveOwner | RecoveryResult:
    try:
        caller = LiveOwner.parse(owner) if owner is not None else None
    except (TypeError, ValueError):
        return refused(RecoveryReason.INVALID_OWNER)
    if caller is None:
        return refused(RecoveryReason.MISSING_OWNER)
    return caller


def fenced_for(current: AvdReservation, binding: RecoveryBinding) -> bool:
    """Whether a reservation is already fenced by this exact recovery request."""
    return current.state is ReservationState.STOPPING and current.recovery_digest == binding.digest


def owner_record_refusal(owner_record: OwnedSession, binding: RecoveryBinding) -> RecoveryResult | None:
    if owner_record.owner != binding.owner.value:
        return refused(RecoveryReason.NOT_OWNER)
    if owner_record.generation != binding.expected_generation:
        return refused(RecoveryReason.STALE_GENERATION)
    if owner_record.avd != binding.request.avd or owner_record.folder.resolve() != binding.folder:
        return refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    return None


def held_reservation_refusal(
    current: AvdReservation, existing_sidecar: RecoveryRead, binding: RecoveryBinding
) -> RecoveryResult | None:
    if not reservation_matches(current, binding):
        return refused(RecoveryReason.STALE_GENERATION)
    if _request_changed(existing_sidecar, binding):
        return refused(RecoveryReason.REQUEST_MISMATCH)
    if current.state is not ReservationState.ERROR and not fenced_for(current, binding):
        return refused(RecoveryReason.ORDINARY_SESSION)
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


def recover_without_owner_record(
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
        if reservation_matches(current, binding) and fenced_for(current, binding):
            return finish_receipt(store, recovery_store, binding, record.progress)
        return refused(RecoveryReason.STALE_GENERATION)
    if (binding.folder / "live-owner.json").exists():
        return refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)
    if SessionFile.read(binding.folder) is not None:
        return refused(RecoveryReason.ORDINARY_SESSION)
    return refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)


def already_recovered_or_unverifiable(
    store: ReservationStore, existing_sidecar: RecoveryRead, binding: RecoveryBinding
) -> RecoveryResult:
    record = existing_sidecar.record
    if record is not None and has_matching_receipt(existing_sidecar, binding):
        return _already_recovered(store, binding, record.progress)
    return refused(RecoveryReason.OWNERSHIP_UNVERIFIABLE)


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
