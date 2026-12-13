"""Generation-scoped cleanup for opt-in shared Android live sessions."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path

from screenshot_tool.file_lock import file_lock
from screenshot_tool.live_control import SessionFile, SessionGone, send_line
from screenshot_tool.live_owned_stop import SHUTDOWN_TIMEOUT_SECONDS, stop_reservation_processes
from screenshot_tool.live_ownership import LiveOwner, OwnedSession
from screenshot_tool.live_reservations import AvdReservation, ReservationState, ReservationStore


@dataclass(frozen=True)
class OwnedCleanupResult:
    """Typed result for the stop-owned lifecycle command."""

    ok: bool
    action: str
    reason: str

    @property
    def schema_version(self) -> int:
        """Version of the public JSON response contract."""
        return 1

    @property
    def exit_code(self) -> int:
        """Map successful cleanup/no-op and failed cleanup to process exit codes."""
        return 0 if self.ok else 1

    def to_data(self) -> dict[str, object]:
        """Return the credential-free command response shape."""
        return {
            "ok": self.ok,
            "schema_version": self.schema_version,
            "action": self.action,
            "reason": self.reason,
        }


def cleanup_owned(
    folder: str | Path,
    owner: str | LiveOwner | None,
    *,
    store: ReservationStore | None = None,
) -> OwnedCleanupResult:
    """Stop and release only resources recorded for this caller's generation."""
    try:
        caller = LiveOwner.parse(owner) if isinstance(owner, str) else owner
        if caller is None:
            return _noop("missing_owner")
        caller = LiveOwner.parse(caller.value)
    except (TypeError, ValueError):
        return _noop("invalid_owner")

    directory = Path(folder).expanduser().resolve()
    if not directory.is_dir():
        return _noop("folder_absent")

    reservations = store or ReservationStore()
    reservations.directory.mkdir(parents=True, exist_ok=True)
    lock_path = reservations.directory / "owned-cleanup.lock"
    with file_lock(lock_path):
        record = OwnedSession.read_owner_record(directory)
        session = SessionFile.read(directory)
        if record is None and session is not None:
            return _noop("ordinary_session")
        owned = _reservations_for_folder(reservations, directory, caller, record)
        if not owned:
            return _noop("not_owned")

        return _stop_and_release(reservations, directory, caller, owned, session is not None)


def _stop_and_release(
    store: ReservationStore,
    directory: Path,
    caller: LiveOwner,
    owned: list[AvdReservation],
    has_session: bool,
) -> OwnedCleanupResult:
    """Fence, stop and release the owned reservations while the cleanup lock is held."""
    fenced = _fence(store, owned)
    if fenced is None:
        return _fail_all(store, owned, "reservation_changed")

    if has_session:
        with contextlib.suppress(SessionGone):
            send_line(directory, '{"command":"stop"}', timeout=SHUTDOWN_TIMEOUT_SECONDS)

    for reservation in fenced:
        failure = stop_reservation_processes(reservation)
        if failure:
            return _fail_all(store, fenced, failure)

    current_record = OwnedSession.read_owner_record(directory)
    if current_record is not None and _record_matches(current_record, caller, fenced):
        SessionFile.remove(directory)
        (directory / "live-owner.json").unlink(missing_ok=True)

    for reservation in fenced:
        if not store.release(reservation.avd, reservation.generation):
            return _fail_all(store, fenced, "reservation_release_unconfirmed")

    return OwnedCleanupResult(True, "stopped", "owned_resources_cleaned")


def _fence(store: ReservationStore, owned: list[AvdReservation]) -> list[AvdReservation] | None:
    """Mark every reservation stopping and re-read it; None when any changed meanwhile."""
    for reservation in owned:
        if not store.update(
            reservation.avd,
            reservation.generation,
            state=ReservationState.STOPPING,
            ready=False,
        ):
            return None
    return _reload_fenced(store, owned)


def _reservations_for_folder(
    store: ReservationStore,
    folder: Path,
    owner: LiveOwner,
    record: OwnedSession | None,
) -> list[AvdReservation]:
    """Find this owner's reservations by both their folder and record generation."""
    if record is not None and record.owner != owner.value:
        return []
    target_folder = str(folder.resolve())
    matches = [
        reservation
        for reservation in store.list()
        if reservation.owner == owner.value
        and reservation.folder
        and _same_folder(reservation.folder, target_folder)
    ]
    return matches


def _reload_fenced(
    store: ReservationStore, owned: list[AvdReservation]
) -> list[AvdReservation] | None:
    """Re-read fenced reservations so identities recorded before fencing are stopped too."""
    reloaded: list[AvdReservation] = []
    for reservation in owned:
        current = store.held_avd(reservation.avd)
        if current is None or current.generation != reservation.generation:
            return None
        reloaded.append(current)
    return reloaded


def _same_folder(first: str, second: str) -> bool:
    try:
        return Path(first).resolve() == Path(second).resolve()
    except OSError:
        return False


def _record_matches(
    record: OwnedSession,
    owner: LiveOwner,
    reservations: list[AvdReservation],
) -> bool:
    return record.owner == owner.value and any(
        reservation.generation == record.generation
        and reservation.avd == record.avd
        for reservation in reservations
    )


def _fail_all(
    store: ReservationStore,
    reservations: list[AvdReservation],
    reason: str,
) -> OwnedCleanupResult:
    """Keep the generation occupied and visible as an error after uncertainty."""
    for reservation in reservations:
        store.update(
            reservation.avd,
            reservation.generation,
            state=ReservationState.ERROR,
            ready=False,
        )
    return OwnedCleanupResult(False, "failed", reason)


def _noop(reason: str) -> OwnedCleanupResult:
    return OwnedCleanupResult(True, "noop", reason)
