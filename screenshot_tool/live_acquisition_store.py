"""Durable, owner-and-attempt keyed owned-start evidence store.

Lock order: the shared owned-cleanup (lifecycle) lock, then the attempt lock, then any
per-AVD reservation lock. The fence is released before cleanup runs because cleanup takes
the lifecycle lock itself and the file lock is not re-entrant.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from screenshot_tool.file_lock import file_lock
from screenshot_tool.live_acquisition_fence import FencedAttempt
from screenshot_tool.live_acquisition_records import (
    ACQUISITION_DIR_NAME,
    REASON_ATTEMPT_CONFLICT,
    REASON_CORRUPT_RECORD,
    REASON_FOLDER_CONFLICT,
    REASON_LOCK_REENTRY,
    AcquisitionConflict,
    AcquisitionCorrupt,
    read_record,
)
from screenshot_tool.live_acquisition_types import (
    AcquisitionReply,
    FolderInstance,
    OwnedStartRequest,
)
from screenshot_tool.live_recovery_types import RECOVERY_LOCK_SECONDS
from screenshot_tool.live_reservations import ReservationStore

_held = threading.local()


class AcquisitionStore:
    """Store records beside reservations, outside session folders, and never expire them."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    @classmethod
    def for_reservations(cls, reservations: ReservationStore) -> AcquisitionStore:
        return cls(reservations.directory / ACQUISITION_DIR_NAME)

    def _key(self, owner: str, attempt_id: str) -> str:
        return hashlib.sha256(f"{owner}\0{attempt_id}".encode()).hexdigest()

    def _record_path(self, owner: str, attempt_id: str) -> Path:
        return self.directory / f"acquisition-{self._key(owner, attempt_id)}.json"

    def attempt_lock_path(self, owner: str, attempt_id: str) -> Path:
        return self._record_path(owner, attempt_id).with_suffix(".lock")

    @contextmanager
    def fence(
        self,
        reservations: ReservationStore,
        owner: str,
        attempt_id: str,
        *,
        timeout: float = RECOVERY_LOCK_SECONDS,
    ) -> Iterator[FencedAttempt]:
        """Hold the lifecycle lock, then the attempt lock, for intent and AVD acquisition."""
        if getattr(_held, "fence", False):
            raise RuntimeError(REASON_LOCK_REENTRY)
        _held.fence = True
        try:
            with (
                reservations.owned_cleanup_lock(timeout=timeout),
                file_lock(self.attempt_lock_path(owner, attempt_id), timeout=timeout),
            ):
                yield FencedAttempt(self._record_path(owner, attempt_id))
        finally:
            _held.fence = False

    @contextmanager
    def attempt_for_generation(
        self, owner: str, upstream_generation: str, *, timeout: float = RECOVERY_LOCK_SECONDS
    ) -> Iterator[FencedAttempt | None]:
        """Lock the one record naming this owner's generation; the caller holds the lifecycle lock."""
        path = self.find_generation(owner, upstream_generation)
        if path is None:
            yield None
            return
        with file_lock(path.with_suffix(".lock"), timeout=timeout):
            yield FencedAttempt(path)

    def find_generation(self, owner: str, upstream_generation: str) -> Path | None:
        """Generations are random per attempt; any unreadable record fails closed."""
        if not self.directory.is_dir():
            return None
        matches: list[Path] = []
        for path in sorted(self.directory.glob("acquisition-*.json")):
            record = read_record(path)
            if record is not None and (record.binding.owner, record.upstream_generation) == (
                owner,
                upstream_generation,
            ):
                matches.append(path)
        if len(matches) > 1:
            raise AcquisitionCorrupt(REASON_CORRUPT_RECORD)
        return matches[0] if matches else None

    def replay(self, owner: str, request: OwnedStartRequest, folder: Path) -> AcquisitionReply:
        """Read an original attempt without adopting status or launching resources."""
        path = self._record_path(owner, request.attempt_id)
        with file_lock(path.with_suffix(".lock")):
            current = read_record(path)
        if current is None:
            return AcquisitionReply(None)
        if current.binding.owner != owner or current.binding.request != request:
            raise AcquisitionConflict(REASON_ATTEMPT_CONFLICT)
        if not folder.expanduser().exists():
            # Evidence outlives a retired folder; only a different live instance is refused.
            if str(folder.expanduser().resolve()) != current.binding.folder.path:
                raise AcquisitionConflict(REASON_FOLDER_CONFLICT)
            return AcquisitionReply(current)
        if FolderInstance.capture(folder) != current.binding.folder:
            raise AcquisitionConflict(REASON_FOLDER_CONFLICT)
        return AcquisitionReply(current)
