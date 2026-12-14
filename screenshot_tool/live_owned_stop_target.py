"""Find the one reservation a stop-owned call may recover, failing closed on any doubt."""

from __future__ import annotations

from pathlib import Path

from screenshot_tool.live_ownership import LiveOwner, OwnedSession
from screenshot_tool.live_recovery_state import RecoveryBinding, RecoveryRead, RecoveryRecord
from screenshot_tool.live_recovery_store import RecoveryReadStatus
from screenshot_tool.live_reservations import AvdReservation, ReservationState, ReservationStore


def held_for_folder(
    store: ReservationStore, folder: Path, owner: LiveOwner, generation: str | None
) -> list[AvdReservation]:
    """Return the caller's reservations for this session folder and generation."""
    target_folder = str(folder.resolve())
    return [
        item
        for item in store.list()
        if item.owner == owner.value
        and item.folder
        and _same_folder(item.folder, target_folder)
        and (generation is None or item.generation == generation)
    ]


def recovery_reservation(
    held: list[AvdReservation],
    owner_record: OwnedSession | None,
    sidecar: RecoveryRead,
    owner: LiveOwner,
    generation: str | None,
    folder: Path,
) -> AvdReservation | None:
    """Return the ERROR or interrupted STOPPING reservation to recover, or None."""
    if generation is None:
        return None
    if owner_record is not None:
        return _owned_target(held, owner_record, sidecar, owner, generation, folder)
    return _receipted_target(held, sidecar, owner, generation, folder)


def unreceipted_orphan(
    held: list[AvdReservation],
    owner_record: OwnedSession | None,
    sidecar: RecoveryRead,
    owner: LiveOwner,
    generation: str | None,
    folder: Path,
) -> bool:
    """A matching sidecar without receipt, owner record or reservation cannot be proven safe."""
    record = sidecar.record
    return (
        generation is not None
        and owner_record is None
        and record is not None
        and _sidecar_matches(sidecar, owner, generation, folder, record.avd)
        and not record.completion_receipt
        and not held
    )


def bound_to(record: RecoveryRecord, owner: LiveOwner, generation: str, folder: Path) -> bool:
    """Return whether the saved record belongs to this caller, generation and folder."""
    binding = RecoveryBinding(owner, generation, folder, record.request)
    return (
        record.owner == owner.value
        and record.expected_generation == generation
        and record.folder == str(folder.resolve())
        and record.request_digest == binding.digest
    )


def _owned_target(
    held: list[AvdReservation],
    owner_record: OwnedSession,
    sidecar: RecoveryRead,
    owner: LiveOwner,
    generation: str,
    folder: Path,
) -> AvdReservation | None:
    if not _owner_record_matches(owner_record, owner, generation, folder):
        return None
    matches = [item for item in held if item.avd == owner_record.avd]
    if len(matches) != 1:
        return None
    item = matches[0]
    if item.state is ReservationState.ERROR:
        return item
    if _interrupted_claim(item, sidecar, owner, generation, folder):
        return item
    return None


def _receipted_target(
    held: list[AvdReservation],
    sidecar: RecoveryRead,
    owner: LiveOwner,
    generation: str,
    folder: Path,
) -> AvdReservation | None:
    record = sidecar.record
    if record is None or not record.completion_receipt:
        return None
    if not _sidecar_matches(sidecar, owner, generation, folder, record.avd):
        return None
    matching = [item for item in held if item.avd == record.avd]
    if not matching:
        return AvdReservation(
            owner.value, generation, record.avd, str(folder.resolve()), ReservationState.ERROR
        )
    if len(matching) == 1 and _stopping_for(matching[0], record):
        return matching[0]
    return None


def _owner_record_matches(
    owner_record: OwnedSession, owner: LiveOwner, generation: str, folder: Path
) -> bool:
    return (
        owner_record.owner == owner.value
        and owner_record.generation == generation
        and owner_record.folder.resolve() == folder.resolve()
    )


def _interrupted_claim(
    item: AvdReservation, sidecar: RecoveryRead, owner: LiveOwner, generation: str, folder: Path
) -> bool:
    return (
        item.state is ReservationState.STOPPING
        and item.recovery_digest is not None
        and _sidecar_matches(sidecar, owner, generation, folder, item.avd)
        and sidecar.record is not None
        and item.recovery_digest == sidecar.record.request_digest
    )


def _stopping_for(item: AvdReservation, record: RecoveryRecord) -> bool:
    return item.state is ReservationState.STOPPING and item.recovery_digest == record.request_digest


def _sidecar_matches(
    sidecar: RecoveryRead, owner: LiveOwner, generation: str, folder: Path, avd: str
) -> bool:
    record = sidecar.record
    return (
        sidecar.status is RecoveryReadStatus.VALID
        and record is not None
        and record.avd == avd
        and bound_to(record, owner, generation, folder)
    )


def _same_folder(first: str, second: str) -> bool:
    try:
        return Path(first).resolve() == Path(second).resolve()
    except OSError:
        return False
