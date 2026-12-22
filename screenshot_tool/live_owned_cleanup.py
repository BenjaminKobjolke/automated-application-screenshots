"""Generation-scoped cleanup for opt-in shared Android live sessions."""

from __future__ import annotations

import contextlib
from pathlib import Path

from screenshot_tool import live_acquisition_release
from screenshot_tool.live_acquisition_release import REASON_RECEIPT_UNCONFIRMED, ReleaseTarget
from screenshot_tool.live_acquisition_types import CleanupScope
from screenshot_tool.live_control import SessionFile, SessionGone, send_line
from screenshot_tool.live_owned_cleanup_result import OwnedCleanupResult
from screenshot_tool.live_owned_fence import (
    fence_reservations,
    reservations_for_folder,
    same_holder,
)
from screenshot_tool.live_owned_metadata import (
    REASON_METADATA_UNATTRIBUTABLE,
    OwnedMetadataPin,
    pin_owned_metadata,
)
from screenshot_tool.live_owned_stop import SHUTDOWN_TIMEOUT_SECONDS, stop_reservation_processes
from screenshot_tool.live_ownership import LiveOwner, OwnedSession
from screenshot_tool.live_reservations import AvdReservation, ReservationState, ReservationStore
from screenshot_tool.live_session_file import SessionReadKind
from screenshot_tool.process_tree import ProcessObservationKind, observe_process

_RECOVERY_FILE_NAME = "live-recovery.json"


def cleanup_owned(
    folder: str | Path,
    owner: str | LiveOwner | None,
    *,
    store: ReservationStore | None = None,
    expected_generation: str | None = None,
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
    with reservations.owned_cleanup_lock():
        if (directory / _RECOVERY_FILE_NAME).exists():
            return _noop("recovery_in_progress")
        record = OwnedSession.read_owner_record(directory)
        # Any session file without an owner marker, readable or not, is not ours to touch.
        if record is None and SessionFile.snapshot(directory).kind is not SessionReadKind.MISSING:
            return _noop("ordinary_session")
        owned = reservations_for_folder(
            reservations, directory, caller, record, expected_generation
        )
        if not owned:
            return _reconcile_or_noop(reservations, caller, expected_generation)

        return _stop_and_release(reservations, directory, caller, owned)


def _stop_and_release(
    store: ReservationStore,
    directory: Path,
    caller: LiveOwner,
    owned: list[AvdReservation],
) -> OwnedCleanupResult:
    """Fence, stop and release the owned reservations while the cleanup lock is held."""
    fenced = fence_reservations(store, owned)
    if fenced is None:
        return _fail_all(store, owned, "reservation_changed")
    # Attribute the folder metadata before anything is stopped; uncertainty stops nothing.
    metadata = pin_owned_metadata(directory, caller, fenced)
    if metadata is None:
        return _fail_all(store, fenced, REASON_METADATA_UNATTRIBUTABLE)

    _request_server_stop(store, directory, fenced, metadata)
    for reservation in fenced:
        failure = stop_reservation_processes(reservation)
        if failure:
            return _fail_all(store, fenced, failure)
    # Proof of shutdown is durable before any metadata or reservation is removed.
    if not _record_upstream(store, caller, fenced, released=False):
        return _fail_all(store, fenced, REASON_RECEIPT_UNCONFIRMED)

    if not metadata.remove().ok:
        return _fail_all(store, fenced, REASON_METADATA_UNATTRIBUTABLE)
    for reservation in fenced:
        if not store.release(reservation.avd, reservation.generation):
            return _fail_all(store, fenced, "reservation_release_unconfirmed")
    if not _record_upstream(store, caller, fenced, released=True):
        return OwnedCleanupResult(False, "failed", REASON_RECEIPT_UNCONFIRMED)
    return OwnedCleanupResult(True, "stopped", "owned_resources_cleaned")


def _request_server_stop(
    store: ReservationStore, directory: Path, fenced: list[AvdReservation], metadata: OwnedMetadataPin
) -> None:
    """Ask the pinned session's own server to stop; the process stop that follows never relies on it."""
    record = metadata.record
    if metadata.session is None or record is None:
        return
    for reservation in fenced:
        if reservation.generation == record.generation and reservation.avd == record.avd:
            with contextlib.suppress(SessionGone):
                _send_owned_stop(store, directory, reservation)
            return


def _record_upstream(
    store: ReservationStore, caller: LiveOwner, fenced: list[AvdReservation], *, released: bool
) -> bool:
    """Owned stop proves upstream cleanup only; it never discharges App restoration obligations."""
    return all(
        live_acquisition_release.record_release(
            ReleaseTarget(store, caller.value, reservation.generation), CleanupScope.UPSTREAM, released=released
        )
        for reservation in fenced
    )


def _reconcile_or_noop(
    store: ReservationStore, caller: LiveOwner, expected_generation: str | None
) -> OwnedCleanupResult:
    """A retry may finish only a release whose shutdown proof was already persisted."""
    if expected_generation is not None and live_acquisition_release.finish_proven_release(
        ReleaseTarget(store, caller.value, expected_generation)
    ):
        return OwnedCleanupResult(True, "stopped", "owned_resources_cleaned")
    return _noop("not_owned")


def _send_owned_stop(
    store: ReservationStore, directory: Path, fenced: AvdReservation
) -> None:
    """Dispatch only through a session file still bound to the current recorded server."""
    server = fenced.server
    if server is None:
        return
    current = store.held_avd(fenced.avd)
    if current is None or not same_holder(current, fenced):
        return
    session = SessionFile.read(directory)
    if session is None or session.pid != server.pid:
        return
    if observe_process(server).kind is not ProcessObservationKind.MATCHING:
        return
    if SessionFile.read(directory) != session:
        return
    send_line(
        directory,
        '{"command":"stop"}',
        timeout=SHUTDOWN_TIMEOUT_SECONDS,
        expected_session=session,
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
