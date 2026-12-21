"""Serialization and public error handling for owned-start acquisition evidence."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from screenshot_tool.live_acquisition_types import (
    ACQUISITION_SCHEMA_VERSION,
    ACQUISITION_TRANSITIONS,
    REASON_UNREADABLE_FOLDER,
    REASON_UNSUPPORTED_FOLDER,
    AcquisitionBinding,
    AcquisitionRecord,
    AcquisitionState,
    CleanupScope,
    FolderInstance,
    OwnedStartRequest,
    RestorationEvidence,
    strict_json_object,
)
from screenshot_tool.live_ownership import validate_generation

ACQUISITION_DIR_NAME = "acquisitions"
REASON_ATTEMPT_CONFLICT = "attempt_binding_conflict"
REASON_FOLDER_CONFLICT = "folder_instance_conflict"
REASON_ATTEMPT_NOT_RECORDED = "attempt_not_recorded"
REASON_STATE_REGRESSION = "state_regression"
REASON_SERIAL_CONFLICT = "serial_conflict"
REASON_CORRUPT_RECORD = "corrupt_acquisition_record"
REASON_LOCK_REENTRY = "lifecycle_lock_reentry"
REASON_EVIDENCE_UNAVAILABLE = "acquisition_evidence_unavailable"
REASON_GENERATION_MISMATCH = "generation_mismatch"
REASON_RESTORATION_UNCONFIRMED = "restoration_unconfirmed"
REASON_SCOPE_CONFLICT = "cleanup_scope_conflict"
_PUBLIC_REASONS = frozenset({
    REASON_ATTEMPT_CONFLICT, REASON_CORRUPT_RECORD, REASON_FOLDER_CONFLICT, REASON_LOCK_REENTRY,
    REASON_UNREADABLE_FOLDER, REASON_UNSUPPORTED_FOLDER,
})


class AcquisitionConflict(ValueError):
    """The attempt key exists but names a different immutable binding or progress."""


class AcquisitionCorrupt(ValueError):
    """A stored record cannot be read; it stays unresolved and is never treated as unknown."""


def write_record(path: Path, record: AcquisitionRecord) -> None:
    """Write through a flushed temporary file so readers see the old or the new record only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    binding = record.binding
    data = {
        "schema_version": ACQUISITION_SCHEMA_VERSION,
        "owner": binding.owner,
        "request": binding.request.to_mapping(),
        "folder": binding.folder.to_mapping(),
        "upstream_generation": record.upstream_generation,
        "state": record.state.value,
        "serial": record.serial,
        "cleanup_scope": None if record.cleanup_scope is None else record.cleanup_scope.value,
        "restoration": None if record.restoration is None else record.restoration.to_mapping(),
    }
    descriptor, name = tempfile.mkstemp(prefix=f"{path.stem}-", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        if os.name != "nt":
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)


def read_record(path: Path) -> AcquisitionRecord | None:
    """Return the stored record, None when absent, and fail closed on anything unreadable."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise AcquisitionCorrupt(REASON_CORRUPT_RECORD) from error
    try:
        data: Any = strict_json_object(raw)
        if type(data.get("schema_version")) is not int or data["schema_version"] != ACQUISITION_SCHEMA_VERSION:
            raise ValueError(REASON_CORRUPT_RECORD)
        folder = data["folder"]
        scope = data["cleanup_scope"]
        serial = data["serial"]
        restoration = data.get("restoration")
        state = AcquisitionState(data["state"])
        if state not in ACQUISITION_TRANSITIONS or (serial is not None and not isinstance(serial, str)):
            raise ValueError(REASON_CORRUPT_RECORD)
        return AcquisitionRecord(
            binding=AcquisitionBinding(
                owner=data["owner"],
                request=OwnedStartRequest.from_mapping(data["request"]),
                folder=FolderInstance(str(folder["path"]), int(folder["device"]), int(folder["inode"])),
            ),
            upstream_generation=validate_generation(data["upstream_generation"]),
            state=state,
            serial=serial,
            cleanup_scope=None if scope is None else CleanupScope(scope),
            restoration=None if restoration is None else RestorationEvidence.from_mapping(restoration),
        )
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise AcquisitionCorrupt(REASON_CORRUPT_RECORD) from error


def public_reason(error: BaseException) -> str:
    """Expose only known reason codes, never paths or exception text."""
    reason = str(error)
    return reason if reason in _PUBLIC_REASONS else REASON_EVIDENCE_UNAVAILABLE
