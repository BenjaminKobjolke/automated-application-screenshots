"""Sanitized replies and small identity-safe helpers for recovery coordination."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from screenshot_tool import live_acquisition_release
from screenshot_tool.live_acquisition_release import ReleaseTarget
from screenshot_tool.live_acquisition_types import CleanupScope, RestorationEvidence
from screenshot_tool.live_owned_metadata import remove_owned_metadata
from screenshot_tool.live_recovery_device import RecoveredDevice
from screenshot_tool.live_recovery_state import RecoveryBinding, RecoveryRead, RecoveryReadStatus
from screenshot_tool.live_recovery_store import RecoveryStore
from screenshot_tool.live_recovery_types import (
    ObligationStatus,
    RecoveryAction,
    RecoveryReason,
    RecoveryReply,
    RestorationProgress,
)
from screenshot_tool.live_reservations import AvdReservation, ReservationState, ReservationStore


@dataclass(frozen=True)
class RecoveryResult:
    """Public JSON reply and its process exit code."""

    reply: RecoveryReply
    exit_code: int


def remove_matching_metadata(binding: RecoveryBinding, recovery_store: RecoveryStore) -> bool:
    """Remove only this receipted generation's session and owner markers."""
    read = recovery_store.read()
    if read.record is None:
        return False
    reservation = AvdReservation(
        owner=binding.owner.value,
        generation=binding.expected_generation,
        avd=binding.request.avd,
        folder=str(binding.folder.resolve()),
        state=ReservationState.STOPPING,
        server=read.record.server,
    )
    return remove_owned_metadata(binding.folder, binding.owner, [reservation]).ok


def stop_recovered_device(
    device: RecoveredDevice,
    original: AvdReservation,
    stopper: Callable[[AvdReservation], str | None],
) -> str | None:
    """Stop the exact recovery-bound process and serial without server fallback."""
    reservation = AvdReservation(
        owner=original.owner,
        generation=original.generation,
        avd=original.avd,
        folder=original.folder,
        state=ReservationState.STOPPING,
        server=None,
        emulator=device.emulator,
        serial=device.serial,
    )
    return stopper(reservation)


def reservation_matches(reservation: AvdReservation, binding: RecoveryBinding) -> bool:
    """Check every persisted reservation field against the caller's authority."""
    return (
        reservation.owner == binding.owner.value
        and reservation.generation == binding.expected_generation
        and reservation.avd == binding.request.avd
        and reservation.folder == str(binding.folder.resolve())
    )


def record_matches_binding(record: object, binding: RecoveryBinding) -> bool:
    """Check every sidecar authority field against the immutable recovery binding."""
    return (
        getattr(record, "owner", None) == binding.owner.value
        and getattr(record, "expected_generation", None) == binding.expected_generation
        and getattr(record, "folder", None) == str(binding.folder.resolve())
        and getattr(record, "request", None) == binding.request
        and getattr(record, "request_digest", None) == binding.digest
    )


def save_progress(
    recovery_store: RecoveryStore,
    binding: RecoveryBinding,
    progress: RestorationProgress,
) -> bool:
    """Persist one monotonic obligation update for this recovery binding."""
    return recovery_store.save_progress(binding, progress).status is RecoveryReadStatus.MATCH


def failure_reason(error: Exception) -> RecoveryReason:
    """Map private errors to the stable vocabulary the caller can safely read."""
    message = str(error).lower()
    if "process identity" in message or "process inventory" in message:
        return RecoveryReason.PROCESS_IDENTITY_UNREADABLE
    if "device inventory" in message:
        return RecoveryReason.DEVICE_INVENTORY_UNREADABLE
    if "offline" in message:
        return RecoveryReason.DEVICE_OFFLINE
    if "avd identity" in message:
        return RecoveryReason.AVD_IDENTITY_UNCONFIRMED
    if "boot" in message or isinstance(error, subprocess.TimeoutExpired):
        return RecoveryReason.BOOT_TIMEOUT
    if "restoration" in message:
        return RecoveryReason.RESTORATION_FAILED
    return RecoveryReason.DEVICE_INVENTORY_UNREADABLE


def is_occupied(error: Exception) -> bool:
    """Recognize an unowned same-AVD occupant as a safe refusal."""
    message = str(error).lower()
    return any(
        phrase in message
        for phrase in (
            "occupied by an unowned emulator",
            "occupied without its recorded process",
        )
    )


def is_complete(progress: RestorationProgress) -> bool:
    """Return whether all requested restoration obligations are confirmed."""
    return all(status is not ObligationStatus.PENDING for status in progress.model_dump().values())


def result(
    reason: RecoveryReason,
    action: RecoveryAction,
    exit_code: int,
    *,
    binding: RecoveryBinding | None = None,
    progress: RestorationProgress | None = None,
    released: bool = False,
    complete: bool = False,
) -> RecoveryResult:
    """Create a typed, sanitized public result."""
    reply = RecoveryReply(
        ok=exit_code == 0,
        action=action,
        reason=reason,
        restoration_complete=complete,
        released=released,
        matched_generation=binding.expected_generation if binding else None,
        avd=binding.request.avd if binding else None,
        request_digest=binding.digest if binding else None,
        restoration=progress,
    )
    return RecoveryResult(reply, exit_code)


def has_matching_receipt(read: RecoveryRead, binding: RecoveryBinding) -> bool:
    """Return whether a valid sidecar holds this binding's completion receipt."""
    return (
        read.status is RecoveryReadStatus.VALID
        and read.record is not None
        and read.record.completion_receipt
        and record_matches_binding(read.record, binding)
    )


def record_acquisition_release(
    reservations: ReservationStore, binding: RecoveryBinding, progress: RestorationProgress, *, released: bool
) -> bool:
    """Bind restoration-scope proof or release to the original acquisition, when one is recorded."""
    target = ReleaseTarget(reservations, binding.owner.value, binding.expected_generation)
    evidence = RestorationEvidence(binding.digest, progress)
    return live_acquisition_release.record_release(target, CleanupScope.RESTORATION, evidence, released=released)


def receipt_unconfirmed(binding: RecoveryBinding, progress: RestorationProgress, *, released: bool) -> RecoveryResult:
    """The acquisition receipt could not be written; a retry with the same request reconciles it."""
    return result(
        RecoveryReason.RECEIPT_UNCONFIRMED,
        RecoveryAction.FAILED,
        1,
        binding=binding,
        progress=progress,
        released=released,
        complete=True,
    )


def finish_receipt(
    reservations: ReservationStore,
    recovery_store: RecoveryStore,
    binding: RecoveryBinding,
    progress: RestorationProgress,
) -> RecoveryResult:
    """Persist acquisition proof, remove receipted metadata, release last, then confirm release."""
    if not record_acquisition_release(reservations, binding, progress, released=False):
        return receipt_unconfirmed(binding, progress, released=False)
    try:
        if not remove_matching_metadata(binding, recovery_store):
            return result(
                RecoveryReason.SHUTDOWN_UNCONFIRMED,
                RecoveryAction.FAILED,
                1,
                binding=binding,
                progress=progress,
                complete=True,
            )
        released = reservations.finalize_recovery(binding, recovery_store=recovery_store)
    except OSError:
        released = False
    if not released:
        return result(
            RecoveryReason.SHUTDOWN_UNCONFIRMED,
            RecoveryAction.FAILED,
            1,
            binding=binding,
            progress=progress,
            complete=True,
        )
    if not record_acquisition_release(reservations, binding, progress, released=True):
        return receipt_unconfirmed(binding, progress, released=True)
    return result(
        RecoveryReason.OWNED_RESOURCES_CLEANED,
        RecoveryAction.STOPPED,
        0,
        binding=binding,
        progress=progress,
        released=True,
        complete=True,
    )
