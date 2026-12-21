"""Typed, sanitized contracts for recovering an owned live emulator session."""

from __future__ import annotations

import hashlib
import json
import re
from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr, field_validator

MAX_REQUEST_BYTES = 64 * 1024
RECOVERY_ATTEMPT_SECONDS = 300
RECOVERY_SHUTDOWN_RESERVE_SECONDS = 30
RECOVERY_BOOT_SECONDS = 180
RECOVERY_ADB_CALL_SECONDS = 30
RECOVERY_LOCK_SECONDS = 5

_PACKAGE_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")
_AVD_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class RecoveryModel(BaseModel):
    """Base for strict recovery values that reject extra fields and coercions."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class RotationRequest(RecoveryModel):
    """Saved Android rotation settings to restore, with null meaning deletion."""

    accelerometer_rotation: Literal["0", "1", "null"]
    user_rotation: Literal["0", "1", "2", "3", "null"]


class RestorationRequest(RecoveryModel):
    """The complete set of adapter restoration obligations."""

    uninstall_package: StrictStr | None
    rotation: RotationRequest | None
    network_enabled: StrictBool | None

    @field_validator("uninstall_package")
    @classmethod
    def validate_package(cls, value: str | None) -> str | None:
        if value is not None and not _PACKAGE_PATTERN.fullmatch(value):
            raise ValueError("invalid package identifier")
        return value


class RecoveryRequest(RecoveryModel):
    """Versioned caller request; all restoration obligations are explicit."""

    schema_version: Literal[1]
    avd: StrictStr
    restoration: RestorationRequest

    @field_validator("avd")
    @classmethod
    def validate_avd(cls, value: str) -> str:
        if not _AVD_PATTERN.fullmatch(value):
            raise ValueError("invalid AVD name")
        return value

    @classmethod
    def from_json(cls, payload: str | bytes) -> RecoveryRequest:
        """Parse strict JSON without exposing input or Pydantic error details."""
        try:
            raw = payload.encode("utf-8") if isinstance(payload, str) else payload
            if len(raw) > MAX_REQUEST_BYTES:
                raise ValueError
            parsed = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
            if not isinstance(parsed, dict):
                raise ValueError
            return cls.model_validate(parsed)
        except Exception as error:
            raise ValueError("invalid recovery request") from error


class RecoveryAction(str, Enum):
    """Stable public action categories returned by the recovery command."""

    STOPPED = "stopped"
    NOOP = "noop"
    REFUSED = "refused"
    FAILED = "failed"


class RecoveryReason(str, Enum):
    """Credential-free stable reasons for success, refusal, and failure replies."""

    OWNED_RESOURCES_CLEANED = "owned_resources_cleaned"
    ALREADY_RECOVERED = "already_recovered"
    MISSING_OWNER = "missing_owner"
    INVALID_OWNER = "invalid_owner"
    NOT_OWNER = "not_owner"
    STALE_GENERATION = "stale_generation"
    ORDINARY_SESSION = "ordinary_session"
    OWNERSHIP_UNVERIFIABLE = "ownership_unverifiable"
    REQUEST_MISMATCH = "request_mismatch"
    OCCUPIED = "occupied"
    PROCESS_IDENTITY_UNREADABLE = "process_identity_unreadable"
    DEVICE_INVENTORY_UNREADABLE = "device_inventory_unreadable"
    DEVICE_OFFLINE = "device_offline"
    AVD_IDENTITY_UNCONFIRMED = "avd_identity_unconfirmed"
    BOOT_TIMEOUT = "boot_timeout"
    RESTORATION_FAILED = "restoration_failed"
    SHUTDOWN_UNCONFIRMED = "shutdown_unconfirmed"
    RESTORATION_REQUEST_REQUIRED = "restoration_request_required"
    INVALID_REQUEST = "invalid_request"
    RECEIPT_UNCONFIRMED = "receipt_unconfirmed"


class ShutdownFailure(str, Enum):
    """Sanitized private reasons why owned recovery shutdown was not confirmed."""

    PROCESS_IDENTITY_UNREADABLE = "process_identity_unreadable"
    SERVER_KILL_FAILED = "server_kill_failed"
    SERVER_KILL_UNCONFIRMED = "server_kill_unconfirmed"
    EMULATOR_KILL_FAILED = "emulator_kill_failed"
    EMULATOR_KILL_UNCONFIRMED = "emulator_kill_unconfirmed"
    SERIAL_PROCESS_UNCONFIRMED = "serial_process_unconfirmed"
    EMULATOR_SHUTDOWN_UNCONFIRMED = "emulator_shutdown_unconfirmed"
    DEVICE_OFFLINE = "device_offline"
    DEVICE_INVENTORY_UNREADABLE = "device_inventory_unreadable"
    AVD_IDENTITY_UNCONFIRMED = "avd_identity_unconfirmed"


class ObligationStatus(str, Enum):
    """Durable state for one independently retryable restoration obligation."""

    PENDING = "pending"
    DONE = "done"
    NOT_REQUESTED = "not_requested"


class RestorationProgress(RecoveryModel):
    """Per-obligation progress included in recovery replies and persistence."""

    uninstall_package: ObligationStatus
    rotation: ObligationStatus
    network_enabled: ObligationStatus


class RecoveryReply(RecoveryModel):
    """One-line public result shape for the owned recovery operation."""

    schema_version: Literal[1] = 1
    operation: Literal["recover_owned"] = "recover_owned"
    ok: StrictBool
    action: RecoveryAction
    reason: RecoveryReason
    restoration_complete: StrictBool
    released: StrictBool
    matched_generation: StrictStr | None = None
    avd: StrictStr | None = None
    request_digest: StrictStr | None = None
    restoration: RestorationProgress | None = None


def recovery_request_digest(
    request: RecoveryRequest,
    *,
    owner: str,
    expected_generation: str,
    folder: str | Path,
) -> str:
    """Bind the immutable request to its caller, generation, folder, and AVD."""
    canonical_folder = Path(folder).resolve(strict=False).as_posix()
    bound_request = {
        "owner": owner,
        "expected_generation": expected_generation,
        "folder": canonical_folder,
        "avd": request.avd,
        "request": request.model_dump(mode="json"),
    }
    encoded = json.dumps(
        bound_request,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result
