"""Typed immutable request and evidence values for owned-start replay."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from screenshot_tool.live_ownership import LiveOwner, validate_generation
from screenshot_tool.live_recovery_types import ObligationStatus, RestorationProgress

ACQUISITION_SCHEMA_VERSION = 1
ACQUISITION_MAX_BYTES = 16_384
_ID = re.compile(r"[A-Za-z0-9._-]{1,128}\Z", re.ASCII)
_REQUEST_KEYS = frozenset({"schema_version", "attempt_id", "app_generation", "slot", "expected_avd"})

REASON_REQUEST_TOO_LARGE = "request_too_large"
REASON_INVALID_REQUEST = "invalid_request"
REASON_DUPLICATE_REQUEST_KEY = "duplicate_request_key"
REASON_INVALID_REQUEST_FIELDS = "invalid_request_fields"
REASON_UNSUPPORTED_SCHEMA = "unsupported_schema_version"
REASON_INVALID_REQUEST_VALUE = "invalid_request_value"
REASON_UNREADABLE_FOLDER = "unreadable_folder_identity"
REASON_UNSUPPORTED_FOLDER = "unsupported_folder_identity"

OPERATION_OWNED_START = "owned_start"
OPERATION_OWNED_START_RESULT = "owned_start_result"


class AcquisitionState(str, Enum):
    """Evidence state recorded for one original attempt."""

    UNKNOWN = "unknown"
    INTENT = "intent"
    ACQUIRED_UNRESOLVED = "acquired_unresolved"
    SHUTDOWN_PROVEN = "shutdown_proven"
    UPSTREAM_RELEASED = "upstream_released"
    NO_ACQUISITION = "no_acquisition"


# Allowed forward moves; terminal states never change, so a retry cannot rewrite them.
ACQUISITION_TRANSITIONS: dict[AcquisitionState, frozenset[AcquisitionState]] = {
    AcquisitionState.INTENT: frozenset({
        AcquisitionState.INTENT, AcquisitionState.ACQUIRED_UNRESOLVED, AcquisitionState.NO_ACQUISITION,
    }),
    AcquisitionState.ACQUIRED_UNRESOLVED: frozenset({
        AcquisitionState.ACQUIRED_UNRESOLVED, AcquisitionState.SHUTDOWN_PROVEN,
    }),
    # Shutdown proof is persisted before metadata removal; only a confirmed release ends it.
    AcquisitionState.SHUTDOWN_PROVEN: frozenset({
        AcquisitionState.SHUTDOWN_PROVEN, AcquisitionState.UPSTREAM_RELEASED,
    }),
    AcquisitionState.UPSTREAM_RELEASED: frozenset({AcquisitionState.UPSTREAM_RELEASED}),
    AcquisitionState.NO_ACQUISITION: frozenset({AcquisitionState.NO_ACQUISITION}),
}


class CleanupScope(str, Enum):
    """What a recorded cleanup proves: upstream resources only, or the full restoration request."""

    UPSTREAM = "upstream"
    RESTORATION = "restoration"


@dataclass(frozen=True)
class RestorationEvidence:
    """The immutable restoration request digest and the per-obligation progress it reached."""

    request_digest: str
    progress: RestorationProgress

    @property
    def complete(self) -> bool:
        return all(status is not ObligationStatus.PENDING for status in self.progress.model_dump().values())

    def to_mapping(self) -> dict[str, Any]:
        return {"request_digest": self.request_digest, "progress": self.progress.model_dump(mode="json")}

    @classmethod
    def from_mapping(cls, value: Any) -> RestorationEvidence:
        if not isinstance(value, dict) or set(value) != {"request_digest", "progress"}:
            raise ValueError("invalid restoration evidence")
        if not isinstance(value["request_digest"], str) or not value["request_digest"]:
            raise ValueError("invalid restoration evidence")
        progress = RestorationProgress.model_validate(
            {key: ObligationStatus(status) for key, status in value["progress"].items()}
        )
        return cls(value["request_digest"], progress)


def strict_json_object(raw: bytes | str) -> Any:
    """Decode JSON, refusing duplicate keys that would make the request ambiguous."""

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(REASON_DUPLICATE_REQUEST_KEY)
            result[key] = value
        return result

    try:
        return json.loads(raw, object_pairs_hook=unique)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(REASON_INVALID_REQUEST) from error


@dataclass(frozen=True)
class OwnedStartRequest:
    """The App-side identity that can be used for idempotent start replay."""

    attempt_id: str
    app_generation: str
    slot: int
    expected_avd: str

    def __post_init__(self) -> None:
        if not isinstance(self.attempt_id, str) or not _ID.fullmatch(self.attempt_id):
            raise ValueError(REASON_INVALID_REQUEST_VALUE)
        if not isinstance(self.app_generation, str):
            raise ValueError(REASON_INVALID_REQUEST_VALUE)
        try:
            validate_generation(self.app_generation)
        except ValueError as error:
            raise ValueError(REASON_INVALID_REQUEST_VALUE) from error
        if type(self.slot) is not int or self.slot < 1:
            raise ValueError(REASON_INVALID_REQUEST_VALUE)
        if not isinstance(self.expected_avd, str) or not _ID.fullmatch(self.expected_avd):
            raise ValueError(REASON_INVALID_REQUEST_VALUE)

    @classmethod
    def from_json(cls, raw: bytes) -> OwnedStartRequest:
        if len(raw) > ACQUISITION_MAX_BYTES:
            raise ValueError(REASON_REQUEST_TOO_LARGE)
        return cls.from_mapping(strict_json_object(raw))

    @classmethod
    def from_mapping(cls, value: Any) -> OwnedStartRequest:
        if not isinstance(value, dict) or set(value) != _REQUEST_KEYS:
            raise ValueError(REASON_INVALID_REQUEST_FIELDS)
        if type(value["schema_version"]) is not int or value["schema_version"] != ACQUISITION_SCHEMA_VERSION:
            raise ValueError(REASON_UNSUPPORTED_SCHEMA)
        return cls(value["attempt_id"], value["app_generation"], value["slot"], value["expected_avd"])

    def to_mapping(self) -> dict[str, Any]:
        return {
            "schema_version": ACQUISITION_SCHEMA_VERSION,
            "attempt_id": self.attempt_id,
            "app_generation": self.app_generation,
            "slot": self.slot,
            "expected_avd": self.expected_avd,
        }


@dataclass(frozen=True)
class FolderInstance:
    """Canonical folder path plus the filesystem identity of that exact directory."""

    path: str
    device: int
    inode: int

    @classmethod
    def capture(cls, folder: Path) -> FolderInstance:
        try:
            canonical = folder.expanduser().resolve(strict=True)
            info = canonical.stat()
        except OSError as error:
            raise ValueError(REASON_UNREADABLE_FOLDER) from error
        if not canonical.is_dir() or info.st_ino <= 0:
            raise ValueError(REASON_UNSUPPORTED_FOLDER)
        return cls(str(canonical), info.st_dev, info.st_ino)

    def to_mapping(self) -> dict[str, Any]:
        return {"path": self.path, "device": self.device, "inode": self.inode}


@dataclass(frozen=True)
class AcquisitionBinding:
    """Immutable owner, original request and folder instance; never the upstream generation."""

    owner: str
    request: OwnedStartRequest
    folder: FolderInstance

    def __post_init__(self) -> None:
        LiveOwner.parse(self.owner)

    @classmethod
    def for_folder(cls, owner: str, request: OwnedStartRequest, folder: Path) -> AcquisitionBinding:
        return cls(owner, request, FolderInstance.capture(folder))


@dataclass(frozen=True)
class AcquisitionRecord:
    """Durable evidence for one original attempt; binding and generation never change."""

    binding: AcquisitionBinding
    upstream_generation: str
    state: AcquisitionState = AcquisitionState.INTENT
    serial: str | None = None
    cleanup_scope: CleanupScope | None = None
    restoration: RestorationEvidence | None = None

    @property
    def released(self) -> bool:
        return self.state is AcquisitionState.UPSTREAM_RELEASED

    @property
    def restoration_complete(self) -> bool:
        """Only a released receipt for a completed restoration request discharges App obligations."""
        return self.released and self.cleanup_scope is CleanupScope.RESTORATION and self.restoration is not None


@dataclass(frozen=True)
class AcquisitionReply:
    """Replayable reply; no record means the provider cannot say anything (unknown)."""

    record: AcquisitionRecord | None

    @property
    def state(self) -> AcquisitionState:
        return AcquisitionState.UNKNOWN if self.record is None else self.record.state


def acquisition_envelope(
    operation: str,
    owner: str,
    request: OwnedStartRequest,
    record: AcquisitionRecord | None,
    *,
    unrecorded_state: AcquisitionState = AcquisitionState.UNKNOWN,
) -> dict[str, Any]:
    """Versioned reply evidence; without a record only the request is echoed, never a generation."""
    folder = None if record is None else record.binding.folder.to_mapping()
    return {
        "schema_version": ACQUISITION_SCHEMA_VERSION,
        "operation": operation,
        "recorded": record is not None,
        "owner": owner,
        "request": request.to_mapping(),
        "folder": folder,
        "avd": request.expected_avd,
        "upstream_generation": None if record is None else record.upstream_generation,
        "serial": None if record is None else record.serial,
        "state": (unrecorded_state if record is None else record.state).value,
        "cleanup_scope": None if record is None or record.cleanup_scope is None else record.cleanup_scope.value,
        "released": record is not None and record.released,
        "restoration_complete": record is not None and record.restoration_complete,
        "restoration": None if record is None or record.restoration is None else record.restoration.to_mapping(),
    }
