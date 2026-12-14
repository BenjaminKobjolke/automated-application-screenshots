"""Recovery-only compare-and-transition operations on a held AVD reservation."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from screenshot_tool.file_lock import file_lock
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import AvdReservation, ReservationState, ReservationStore
from screenshot_tool.process_tree import ProcessIdentity

if TYPE_CHECKING:
    from screenshot_tool.live_recovery_state import RecoveryBinding, RecoveryRecord
    from screenshot_tool.live_recovery_store import RecoveryStore


def claim_recovery(store: ReservationStore, binding: RecoveryBinding) -> bool:
    """Fence only a validated ERROR reservation and accept the same interrupted claim."""
    path = store.reservation_path(binding.request.avd)
    with file_lock(path.with_suffix(".lock")):
        current = store._read(path, binding.request.avd)
        if current is None:
            return False
        if not _reservation_matches_binding(current, binding):
            return False
        if not _owner_record_matches(binding):
            return False
        sidecar = _matching_recovery_record(binding)
        if sidecar is None:
            return False
        if current.state is ReservationState.ERROR and current.recovery_digest in {
            None,
            binding.digest,
        }:
            if sidecar.completion_receipt:
                return False
            store._write_atomic(
                path,
                replace(
                    current,
                    state=ReservationState.STOPPING,
                    ready=False,
                    recovery_digest=binding.digest,
                ),
            )
            return True
        return current.state is ReservationState.STOPPING and current.recovery_digest == binding.digest


def fail_recovery(store: ReservationStore, binding: RecoveryBinding) -> bool:
    """Keep an uncertain exact recovery claim visible as ERROR for its owner to retry."""
    path = store.reservation_path(binding.request.avd)
    with file_lock(path.with_suffix(".lock")):
        current = store._read(path, binding.request.avd)
        if current is None or current.state is not ReservationState.STOPPING:
            return False
        if current.recovery_digest != binding.digest:
            return False
        if not _reservation_matches_binding(current, binding):
            return False
        if not _owner_record_matches(binding):
            return False
        if _matching_recovery_record(binding, allow_complete=False) is None:
            return False
        store._write_atomic(path, replace(current, state=ReservationState.ERROR, ready=False))
        return True


def update_recovery(
    store: ReservationStore,
    binding: RecoveryBinding,
    *,
    server: ProcessIdentity | None = None,
    emulator: ProcessIdentity | None = None,
    serial: str | None = None,
) -> bool:
    """Record resources only when the exact recovery fence and owner marker remain current."""
    path = store.reservation_path(binding.request.avd)
    with file_lock(path.with_suffix(".lock")):
        current = store._read(path, binding.request.avd)
        if current is None:
            return False
        if current.state is not ReservationState.STOPPING:
            return False
        if current.recovery_digest != binding.digest:
            return False
        if not _reservation_matches_binding(current, binding):
            return False
        if not _owner_record_matches(binding):
            return False
        if _matching_recovery_record(binding, allow_complete=False) is None:
            return False
        store._write_atomic(
            path,
            replace(
                current,
                server=server if server is not None else current.server,
                emulator=emulator if emulator is not None else current.emulator,
                serial=serial if serial is not None else current.serial,
                ready=False,
            ),
        )
        return True


def finalize_recovery(
    store: ReservationStore,
    binding: RecoveryBinding,
    *,
    recovery_store: RecoveryStore,
) -> bool:
    """Release last, after the exact recovery claim has a durable success receipt."""
    if not _receipt_matches_binding(recovery_store, binding):
        return False
    path = store.reservation_path(binding.request.avd)
    with file_lock(path.with_suffix(".lock")):
        current = store._read(path, binding.request.avd)
        if current is None:
            return False
        if current.state is not ReservationState.STOPPING:
            return False
        if current.recovery_digest != binding.digest:
            return False
        if not _reservation_matches_binding(current, binding):
            return False
        path.unlink(missing_ok=True)
        return True


def _receipt_matches_binding(recovery_store: RecoveryStore, binding: RecoveryBinding) -> bool:
    from screenshot_tool.live_recovery_store import RecoveryReadStatus

    sidecar = recovery_store.read()
    record = sidecar.record
    if sidecar.status is not RecoveryReadStatus.VALID or record is None:
        return False
    if not record.completion_receipt:
        return False
    if record.owner != binding.owner.value:
        return False
    if record.expected_generation != binding.expected_generation:
        return False
    if record.folder != str(binding.folder.resolve()):
        return False
    if record.request != binding.request:
        return False
    return record.request_digest == binding.digest


def _owner_record_matches(binding: RecoveryBinding) -> bool:
    record = OwnedSession.read_owner_record(binding.folder)
    return record is not None and record.matches(
        owner=binding.owner.value,
        generation=binding.expected_generation,
        avd=binding.request.avd,
        folder=binding.folder,
    )


def _matching_recovery_record(
    binding: RecoveryBinding, *, allow_complete: bool = True
) -> RecoveryRecord | None:
    from screenshot_tool.live_recovery_store import RecoveryReadStatus, RecoveryStore

    read = RecoveryStore(binding.folder).read()
    record = read.record
    if read.status is not RecoveryReadStatus.VALID or record is None:
        return None
    if record.owner != binding.owner.value:
        return None
    if record.expected_generation != binding.expected_generation:
        return None
    if record.folder != str(binding.folder.resolve()):
        return None
    if record.request != binding.request:
        return None
    if record.request_digest != binding.digest:
        return None
    if not allow_complete and record.completion_receipt:
        return None
    return record


def _reservation_matches_binding(
    reservation: AvdReservation, binding: RecoveryBinding
) -> bool:
    return (
        reservation.owner == binding.owner.value
        and reservation.generation == binding.expected_generation
        and reservation.avd == binding.request.avd
        and reservation.folder == str(binding.folder.resolve())
    )
