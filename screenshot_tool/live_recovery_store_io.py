"""Strict JSON encoding for the private owned-recovery sidecar."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from screenshot_tool.live_ownership import LiveOwner
from screenshot_tool.live_recovery_state import RecoveryRecord
from screenshot_tool.live_recovery_types import (
    ObligationStatus,
    RecoveryRequest,
    RestorationProgress,
    ShutdownFailure,
    recovery_request_digest,
)
from screenshot_tool.process_tree import ProcessIdentity


def record_to_data(record: RecoveryRecord) -> dict[str, Any]:
    """Return only the recovery request, progress, owned identities and receipt."""
    data = _record_to_data(record)
    # Written only when known, so records without launcher evidence keep the earlier exact shape.
    if record.server_launcher is not None:
        data[_LAUNCHER_FIELD] = _identity_to_data(record.server_launcher)
    return data


def _record_to_data(record: RecoveryRecord) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "owner": record.owner,
        "expected_generation": record.expected_generation,
        "folder": record.folder,
        "request": record.request.model_dump(mode="json"),
        "request_digest": record.request_digest,
        "progress": record.progress.model_dump(mode="json"),
        "server": _identity_to_data(record.server),
        "emulator": _identity_to_data(record.emulator),
        "recovery_emulator": _identity_to_data(record.recovery_emulator),
        "serial": record.serial,
        "recovery_serial": record.recovery_serial,
        "completion_receipt": record.completion_receipt,
        "restoration_flushed": record.restoration_flushed,
        "shutdown_failure": record.shutdown_failure.value if record.shutdown_failure else None,
    }


_RECORD_FIELDS = frozenset({
    "schema_version", "owner", "expected_generation", "folder", "request",
    "request_digest", "progress", "server", "emulator", "recovery_emulator",
    "serial", "recovery_serial", "completion_receipt",
})
_LEGACY_RECORD_FIELDS = _RECORD_FIELDS
_RECORD_FIELDS = _RECORD_FIELDS | {"restoration_flushed", "shutdown_failure"}
_LAUNCHER_FIELD = "server_launcher"


def _has_record_schema(data: dict[str, object]) -> bool:
    """Exactly the version-1 sidecar keys, nothing missing and nothing unknown."""
    return (
        set(data) - {_LAUNCHER_FIELD} in (_LEGACY_RECORD_FIELDS, _RECORD_FIELDS)
        and data["schema_version"] == 1
    )


def record_from_data(data: object) -> RecoveryRecord:
    """Parse the exact sidecar schema, rejecting unknown or incomplete evidence."""
    if not isinstance(data, dict) or not _has_record_schema(data):
        raise ValueError("invalid recovery record")
    if not all(isinstance(data[key], str) and data[key] for key in ("owner", "expected_generation", "folder")):
        raise ValueError("invalid recovery identity")
    owner = LiveOwner.parse(data["owner"]).value
    if not isinstance(data["request_digest"], str) or len(data["request_digest"]) != 64:
        raise ValueError("invalid recovery digest")
    if not isinstance(data["completion_receipt"], bool):
        raise ValueError("invalid recovery receipt")
    restoration_flushed = data.get("restoration_flushed", False)
    shutdown_failure = data.get("shutdown_failure")
    if not isinstance(restoration_flushed, bool):
        raise ValueError("invalid restoration marker")
    try:
        parsed_failure = ShutdownFailure(shutdown_failure) if shutdown_failure is not None else None
    except ValueError as error:
        raise ValueError("invalid shutdown failure") from error
    if not all(data[key] is None or isinstance(data[key], str) for key in ("serial", "recovery_serial")):
        raise ValueError("invalid recovery serial")
    request = RecoveryRequest.model_validate(data["request"])
    expected_digest = recovery_request_digest(
        request,
        owner=owner,
        expected_generation=data["expected_generation"],
        folder=Path(data["folder"]),
    )
    if data["request_digest"] != expected_digest:
        raise ValueError("invalid recovery digest")
    record = RecoveryRecord(
        owner=owner,
        expected_generation=data["expected_generation"],
        folder=data["folder"],
        request=request,
        request_digest=data["request_digest"],
        progress=RestorationProgress.model_validate(data["progress"], strict=False),
        server=_identity_from_data(data["server"]),
        emulator=_identity_from_data(data["emulator"]),
        recovery_emulator=_identity_from_data(data["recovery_emulator"]),
        serial=data["serial"],
        recovery_serial=data["recovery_serial"],
        completion_receipt=data["completion_receipt"],
        restoration_flushed=restoration_flushed,
        shutdown_failure=parsed_failure,
        server_launcher=_identity_from_data(data.get(_LAUNCHER_FIELD)),
    )
    if not _progress_matches_request(record):
        raise ValueError("invalid recovery progress")
    return record


def _identity_to_data(identity: ProcessIdentity | None) -> dict[str, int | float | str] | None:
    if identity is None:
        return None
    return {"pid": identity.pid, "create_time": identity.create_time, "marker": identity.marker}


def _identity_from_data(data: object) -> ProcessIdentity | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("invalid process identity")
    if set(data) != {"pid", "create_time", "marker"}:
        raise ValueError("invalid process identity")
    if type(data["pid"]) is not int or type(data["create_time"]) not in (int, float):
        raise ValueError("invalid process identity")
    if not isinstance(data["marker"], str):
        raise ValueError("invalid process identity")
    return ProcessIdentity(data["pid"], float(data["create_time"]), data["marker"])


def reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON object keys rather than silently accepting the last value."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _progress_matches_request(record: RecoveryRecord) -> bool:
    requested = record.request.restoration
    progress = record.progress
    return (
        (progress.uninstall_package is not ObligationStatus.NOT_REQUESTED)
        == (requested.uninstall_package is not None)
        and (progress.rotation is not ObligationStatus.NOT_REQUESTED)
        == (requested.rotation is not None)
        and (progress.network_enabled is not ObligationStatus.NOT_REQUESTED)
        == (requested.network_enabled is not None)
    )
