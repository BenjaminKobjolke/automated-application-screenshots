"""Credential-free status reporting for shared detached sessions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .live_control import SessionFile
from .live_ownership import OWNER_ENV, STATUS_SCHEMA_VERSION, LiveOwner, OwnedSession
from .live_reservations import AvdReservation, ReservationState, ReservationStore

_CAPABILITIES = {
    "ownership": True,
    "stop_owned": True,
    "partial_start_cleanup": True,
    "exclusive_avd_reservation": True,
    "recover_owned": True,
    "stop_owned_error_recovery": True,
    "adapter_restoration": True,
    "owned_start_receipts": 1,
    "legacy_owned_retirement": 1,
}


def owned_status(
    folder: str | Path | None = None,
    *,
    store: ReservationStore | None = None,
) -> dict[str, Any]:
    """Return versioned status without control tokens or process identifiers."""
    try:
        caller = LiveOwner.from_environment()
    except ValueError:
        caller = None
    reservations = (store or ReservationStore()).list()
    result: dict[str, Any] = {
        "ok": True,
        "schema_version": STATUS_SCHEMA_VERSION,
        "capabilities": dict(_CAPABILITIES),
        "recovery_schema_version": 1,
        "owner_variable": OWNER_ENV,
        "reservations": [
            _reservation_data(item, caller.value if caller else None) for item in reservations
        ],
    }
    if folder is not None:
        result["session"] = _session_data(Path(folder).expanduser().resolve(), reservations, caller)
    return result


def _reservation_data(reservation: AvdReservation, owner: str | None) -> dict[str, Any]:
    matches = owner is not None and reservation.owner == owner
    data: dict[str, Any] = {
        "avd": reservation.avd,
        "owner": reservation.owner,
        "owner_matches": matches,
        "state": reservation.state.value,
        "ready": reservation.ready,
        "folder": reservation.folder,
    }
    if matches:
        data["generation"] = reservation.generation
        data["serial"] = reservation.serial
    return data


def _session_data(
    folder: Path,
    reservations: list[AvdReservation],
    caller: LiveOwner | None,
) -> dict[str, Any]:
    record_path = folder / "live-owner.json"
    record = OwnedSession.read_owner_record(folder)
    if record is None:
        if record_path.exists():
            return {"kind": "owned", "owner_matches": False, "state": "error", "ready": False}
        if SessionFile.read(folder) is not None:
            return {"kind": "ordinary", "owner_matches": False, "state": "ready", "ready": True}
        return {"kind": "absent", "owner_matches": False, "state": "error", "ready": False}

    matches = caller is not None and caller.value == record.owner
    reservation = next(
        (
            item
            for item in reservations
            if item.generation == record.generation and item.avd == record.avd
        ),
        None,
    )
    state = reservation.state.value if reservation is not None else ReservationState.ERROR.value
    ready = bool(reservation and reservation.ready and reservation.state is ReservationState.READY)
    data: dict[str, Any] = {
        "kind": "owned",
        "owner_matches": matches,
        "state": state,
        "ready": ready,
    }
    if matches:
        data["generation"] = record.generation
        data["serial"] = reservation.serial if reservation is not None else None
        recovery = _matching_recovery_progress(folder, record)
        if recovery is not None:
            data["recovery"] = recovery
    return data


def _matching_recovery_progress(folder: Path, owner_record: OwnedSession) -> dict[str, Any] | None:
    from .live_recovery_state import RecoveryReadStatus
    from .live_recovery_store import RecoveryStore

    recovery = RecoveryStore(folder).read()
    record = recovery.record
    if recovery.status is not RecoveryReadStatus.VALID or record is None:
        return None
    same_session = (
        record.owner == owner_record.owner
        and record.expected_generation == owner_record.generation
        and record.folder == str(folder.resolve())
        and record.avd == owner_record.avd
    )
    if not same_session:
        return None
    return {
        "restoration": record.progress.model_dump(mode="json"),
        "restoration_complete": all(
            value != "pending" for value in record.progress.model_dump(mode="json").values()
        ),
        "cleanup_confirmed": record.completion_receipt,
    }
