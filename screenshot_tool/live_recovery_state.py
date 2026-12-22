"""Typed immutable values for recovery bindings and persisted state."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from screenshot_tool.live_ownership import LiveOwner
from screenshot_tool.live_recovery_types import (
    RecoveryRequest,
    RestorationProgress,
    ShutdownFailure,
    recovery_request_digest,
)
from screenshot_tool.process_tree import ProcessIdentity


@dataclass(frozen=True)
class RecoveryBinding:
    """Immutable authority and request values used for every recovery comparison."""

    owner: LiveOwner
    expected_generation: str
    folder: Path
    request: RecoveryRequest

    def __post_init__(self) -> None:
        if not self.expected_generation:
            raise ValueError("expected generation is required")

    @property
    def digest(self) -> str:
        """Canonical digest binding request obligations to this exact caller/session."""
        return recovery_request_digest(
            self.request,
            owner=self.owner.value,
            expected_generation=self.expected_generation,
            folder=self.folder,
        )


@dataclass(frozen=True)
class RecoveryRecord:
    """Durable recovery request, per-obligation progress and resource evidence."""

    owner: str
    expected_generation: str
    folder: str
    request: RecoveryRequest
    request_digest: str
    progress: RestorationProgress
    server: ProcessIdentity | None = None
    emulator: ProcessIdentity | None = None
    recovery_emulator: ProcessIdentity | None = None
    serial: str | None = None
    recovery_serial: str | None = None
    completion_receipt: bool = False
    restoration_flushed: bool = False
    shutdown_failure: ShutdownFailure | None = None
    server_launcher: ProcessIdentity | None = None

    @property
    def avd(self) -> str:
        """The AVD is owned by the validated request and is not duplicated on disk."""
        return self.request.avd


class RecoveryReadStatus(str, Enum):
    """Outcome of reading or matching the recovery sidecar."""

    VALID = "valid"
    MATCH = "match"
    MISSING = "missing"
    MISMATCH = "mismatch"
    CORRUPT = "corrupt"


@dataclass(frozen=True)
class RecoveryRead:
    """Typed read result that distinguishes absent, corrupt and mismatched evidence."""

    status: RecoveryReadStatus
    record: RecoveryRecord | None = None
