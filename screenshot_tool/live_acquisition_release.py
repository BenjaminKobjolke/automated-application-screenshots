"""Bind owned cleanup and recovery to the original owned-start acquisition record.

Callers hold the lifecycle (owned-cleanup) lock; this module takes only the attempt lock, so
the documented lock order holds. A session started without the opt-in request has no record,
which keeps recovery-v1 and the compatible owned stop unchanged for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from screenshot_tool.live_acquisition_records import (
    REASON_ATTEMPT_CONFLICT,
    REASON_EVIDENCE_UNAVAILABLE,
    REASON_FOLDER_CONFLICT,
    REASON_SCOPE_CONFLICT,
    read_record,
)
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_acquisition_types import (
    AcquisitionRecord,
    AcquisitionState,
    CleanupScope,
    FolderInstance,
    RestorationEvidence,
)
from screenshot_tool.live_owned_metadata import metadata_absent
from screenshot_tool.live_reservations import ReservationStore

REASON_RECEIPT_UNCONFIRMED = "receipt_unconfirmed"


@dataclass(frozen=True)
class ReleaseTarget:
    """The exact owner and upstream generation whose acquisition evidence may change."""

    reservations: ReservationStore
    owner: str
    generation: str

    @property
    def acquisitions(self) -> AcquisitionStore:
        return AcquisitionStore.for_reservations(self.reservations)


def binding_refusal(target: ReleaseTarget, folder: Path, avd: str, request_digest: str | None) -> str | None:
    """Why the caller's authority differs from the recorded acquisition; None when it matches or none exists."""
    try:
        path = target.acquisitions.find_generation(target.owner, target.generation)
        record = None if path is None else read_record(path)
        if record is None:
            return None
        if record.binding.request.expected_avd != avd:
            return REASON_ATTEMPT_CONFLICT
        if FolderInstance.capture(folder) != record.binding.folder:
            return REASON_FOLDER_CONFLICT
        recorded_digest = None if record.restoration is None else record.restoration.request_digest
        if None not in (request_digest, recorded_digest) and recorded_digest != request_digest:
            return REASON_SCOPE_CONFLICT
        return None
    except (ValueError, OSError):
        return REASON_EVIDENCE_UNAVAILABLE


def record_release(
    target: ReleaseTarget,
    scope: CleanupScope,
    restoration: RestorationEvidence | None = None,
    *,
    released: bool,
) -> bool:
    """Persist shutdown proof (released=False) or confirmed release; True when nothing is recorded."""
    try:
        with target.acquisitions.attempt_for_generation(target.owner, target.generation) as attempt:
            if attempt is None:
                return True
            if released:
                if not _confirmable(attempt.current()):
                    return False
                attempt.confirm_release(target.generation, scope, restoration)
            else:
                attempt.prove_shutdown(target.generation, scope, restoration)
            return True
    except (ValueError, OSError):
        return False


def finish_proven_release(target: ReleaseTarget) -> bool:
    """Confirm a release interrupted after its persisted proof, once the generation holds nothing."""
    try:
        with target.acquisitions.attempt_for_generation(target.owner, target.generation) as attempt:
            if attempt is None:
                return False
            record = attempt.current()
            if record.state is not AcquisitionState.SHUTDOWN_PROVEN or record.cleanup_scope is None:
                return False
            held = target.reservations.held_avd(record.binding.request.expected_avd)
            if held is not None and held.generation == target.generation:
                return False
            if FolderInstance.capture(Path(record.binding.folder.path)) != record.binding.folder:
                return False
            if not _confirmable(record):
                return False
            attempt.confirm_release(target.generation, record.cleanup_scope, record.restoration)
            return True
    except (ValueError, OSError):
        return False


def _confirmable(record: AcquisitionRecord) -> bool:
    """A fresh confirmation needs the bound folder free of owner and session metadata; a replay does not."""
    if record.state is AcquisitionState.UPSTREAM_RELEASED:
        return True
    return metadata_absent(Path(record.binding.folder.path))
