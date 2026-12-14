"""Select ordinary stop or caller-bound recovery for the stop-owned CLI."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from screenshot_tool.live_owned_cleanup import cleanup_owned
from screenshot_tool.live_owned_recovery import recover_owned
from screenshot_tool.live_owned_stop_result import StopOwnedResult, failed, from_recovery, invalid
from screenshot_tool.live_owned_stop_target import (
    bound_to,
    held_for_folder,
    recovery_reservation,
    unreceipted_orphan,
)
from screenshot_tool.live_ownership import (
    LiveOwner,
    OwnedSession,
    read_generation_from_environment,
    validate_generation,
)
from screenshot_tool.live_recovery_state import RecoveryRead, RecoveryRecord
from screenshot_tool.live_recovery_store import RecoveryReadStatus, RecoveryStore
from screenshot_tool.live_recovery_types import RecoveryReason, RecoveryRequest
from screenshot_tool.live_reservations import AvdReservation, ReservationStore


class _SavedRequestMismatch(Exception):
    """The valid recovery sidecar is bound to another request or caller."""


def dispatch_owned_stop(
    folder: str | Path,
    owner: str | None,
    expected_generation: str | None,
    request_file: str | Path | None,
    *,
    environment_generation: str | None = None,
    store: ReservationStore | None = None,
) -> StopOwnedResult:
    """Run legacy cleanup or recover one exact ERROR reservation, failing closed."""
    generation, input_error = _read_generation(
        expected_generation, environment_generation, request_file
    )
    if input_error is not None:
        return input_error

    directory = Path(folder).expanduser().resolve()
    reservations = store or ReservationStore()
    caller = _parse_owner(owner)
    if caller is None or not directory.is_dir():
        return _legacy_cleanup(directory, owner, reservations, generation)
    scope = _StopScope(directory, caller, generation, reservations)

    owner_record = OwnedSession.read_owner_record(directory)
    try:
        sidecar = RecoveryStore(directory).read()
    except TimeoutError:
        return StopOwnedResult(True, "noop", "recovery_in_progress", 0)
    except OSError:
        return failed(RecoveryReason.OWNERSHIP_UNVERIFIABLE.value)
    held = held_for_folder(reservations, directory, caller, generation)
    target = recovery_reservation(held, owner_record, sidecar, caller, generation, directory)
    if target is None:
        if unreceipted_orphan(held, owner_record, sidecar, caller, generation, directory):
            return failed(RecoveryReason.OWNERSHIP_UNVERIFIABLE.value)
        if request_file is not None:
            reason = "ordinary_session" if owner_record is not None else "ownership_unverifiable"
            return failed(reason)
        return _legacy_cleanup(directory, caller, reservations, generation)
    return _recover_target(scope, target, sidecar, request_file)


@dataclass(frozen=True)
class _StopScope:
    """The caller, generation, folder and store one stop-owned call acts on."""

    directory: Path
    caller: LiveOwner
    generation: str | None
    reservations: ReservationStore


def _recover_target(
    scope: _StopScope,
    target: AvdReservation,
    sidecar: RecoveryRead,
    request_file: str | Path | None,
) -> StopOwnedResult:
    generation = scope.generation
    if generation is None:
        return failed("stale_generation")
    if sidecar.status is RecoveryReadStatus.CORRUPT:
        return failed(RecoveryReason.OWNERSHIP_UNVERIFIABLE.value)

    try:
        request = _select_request(
            request_file, sidecar.status, sidecar.record, scope.caller, generation, scope.directory
        )
    except _SavedRequestMismatch:
        return failed(RecoveryReason.REQUEST_MISMATCH.value)
    except (OSError, ValueError):
        return invalid(RecoveryReason.INVALID_REQUEST.value)
    if request is None:
        return failed(RecoveryReason.RESTORATION_REQUEST_REQUIRED.value)
    if request.avd != target.avd:
        return failed(RecoveryReason.OWNERSHIP_UNVERIFIABLE.value)

    try:
        recovered = recover_owned(
            scope.directory, generation, request, scope.caller.value, store=scope.reservations
        )
    except TimeoutError:
        return StopOwnedResult(True, "noop", "recovery_in_progress", 0)
    except Exception:
        return failed(RecoveryReason.OWNERSHIP_UNVERIFIABLE.value)
    return from_recovery(recovered)


def _read_generation(
    explicit: str | None, environment_generation: str | None, request_file: str | Path | None
) -> tuple[str | None, StopOwnedResult | None]:
    environment = (
        read_generation_from_environment()
        if environment_generation is None
        else environment_generation
    )
    if environment is not None and not isinstance(environment, str):
        return None, invalid("invalid_generation")
    generation, input_error = _resolve_generation(explicit, environment)
    if input_error is not None:
        return None, input_error
    if request_file is not None and generation is None:
        return None, invalid("invalid_generation")
    return generation, None


def _resolve_generation(
    explicit: str | None, environment: str | None
) -> tuple[str | None, StopOwnedResult | None]:
    try:
        parsed_explicit = validate_generation(explicit) if explicit is not None else None
        parsed_environment = validate_generation(environment) if environment is not None else None
    except (TypeError, ValueError):
        return None, invalid("invalid_generation")
    conflicting = (
        parsed_explicit is not None
        and parsed_environment is not None
        and parsed_explicit != parsed_environment
    )
    if conflicting:
        return None, invalid("invalid_generation")
    return parsed_explicit or parsed_environment, None


def _parse_owner(owner: str | None) -> LiveOwner | None:
    try:
        return LiveOwner.parse(owner) if owner is not None else None
    except (TypeError, ValueError):
        return None


def _select_request(
    request_file: str | Path | None,
    sidecar_status: RecoveryReadStatus,
    record: RecoveryRecord | None,
    owner: LiveOwner,
    generation: str,
    folder: Path,
) -> RecoveryRequest | None:
    saved_request = None
    if record is not None and sidecar_status is RecoveryReadStatus.VALID:
        if not bound_to(record, owner, generation, folder):
            raise _SavedRequestMismatch
        saved_request = record.request
    if request_file is None:
        return saved_request
    request = RecoveryRequest.from_json(Path(request_file).read_bytes())
    if saved_request is not None and saved_request != request:
        raise _SavedRequestMismatch
    return request


def _legacy_cleanup(
    folder: Path, owner: str | LiveOwner | None, store: ReservationStore, generation: str | None
) -> StopOwnedResult:
    result = cleanup_owned(folder, owner, store=store, expected_generation=generation)
    return StopOwnedResult(result.ok, result.action, result.reason, result.exit_code)
