"""Atomic persistence for a caller-bound owned recovery request and its receipt."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from screenshot_tool.file_lock import file_lock
from screenshot_tool.live_recovery_state import (
    RecoveryBinding,
    RecoveryRead,
    RecoveryReadStatus,
    RecoveryRecord,
)
from screenshot_tool.live_recovery_store_io import (
    record_from_data,
    record_to_data,
    reject_duplicates,
)
from screenshot_tool.live_recovery_types import (
    RECOVERY_LOCK_SECONDS,
    ObligationStatus,
    RestorationProgress,
    ShutdownFailure,
)
from screenshot_tool.process_tree import ProcessIdentity

RECOVERY_RECORD_NAME = "live-recovery.json"


class RecoveryStore:
    """Read and atomically update one session folder's recovery sidecar."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder.resolve()
        self.path = self.folder / RECOVERY_RECORD_NAME
        self.lock_path = self.folder / ".live-recovery.lock"

    def read(self) -> RecoveryRead:
        """Read a complete sidecar without treating corrupt evidence as absent."""
        with file_lock(self.lock_path, timeout=RECOVERY_LOCK_SECONDS):
            return self._read_unlocked()

    def begin(self, binding: RecoveryBinding) -> RecoveryRead:
        """Persist obligations before effects, or require an exact matching retry."""
        if binding.folder.resolve() != self.folder:
            return RecoveryRead(RecoveryReadStatus.MISMATCH)
        self.folder.mkdir(parents=True, exist_ok=True)
        with file_lock(self.lock_path, timeout=RECOVERY_LOCK_SECONDS):
            current = self._read_unlocked()
            if current.status is RecoveryReadStatus.MISSING:
                record = self._new_record(binding)
                self._write_atomic(record)
                return RecoveryRead(RecoveryReadStatus.MATCH, record)
            if current.status is not RecoveryReadStatus.VALID or current.record is None:
                return current
            if _record_matches_binding(current.record, binding):
                return RecoveryRead(RecoveryReadStatus.MATCH, current.record)
            return RecoveryRead(RecoveryReadStatus.MISMATCH, current.record)

    def save_progress(
        self,
        binding: RecoveryBinding,
        progress: RestorationProgress,
        *,
        server: ProcessIdentity | None = None,
        server_launcher: ProcessIdentity | None = None,
        emulator: ProcessIdentity | None = None,
        recovery_emulator: ProcessIdentity | None = None,
        serial: str | None = None,
        recovery_serial: str | None = None,
        restoration_flushed: bool | None = None,
        shutdown_failure: ShutdownFailure | None = None,
    ) -> RecoveryRead:
        """Atomically record truthful progress and the exact launched resources."""
        with file_lock(self.lock_path, timeout=RECOVERY_LOCK_SECONDS):
            current = self._read_unlocked()
            if current.status is not RecoveryReadStatus.VALID or current.record is None:
                return current
            if not _record_matches_binding(current.record, binding):
                return RecoveryRead(RecoveryReadStatus.MISMATCH, current.record)
            if current.record.completion_receipt:
                return RecoveryRead(RecoveryReadStatus.MISMATCH, current.record)
            if not _progress_is_safe(current.record, progress):
                return RecoveryRead(RecoveryReadStatus.MISMATCH, current.record)
            flushed = current.record.restoration_flushed if restoration_flushed is None else restoration_flushed
            if current.record.restoration_flushed and not flushed:
                return RecoveryRead(RecoveryReadStatus.MISMATCH, current.record)
            if flushed and any(
                status is ObligationStatus.PENDING
                for status in progress.model_dump().values()
            ):
                return RecoveryRead(RecoveryReadStatus.MISMATCH, current.record)
            record = RecoveryRecord(
                owner=current.record.owner,
                expected_generation=current.record.expected_generation,
                folder=current.record.folder,
                request=current.record.request,
                request_digest=current.record.request_digest,
                progress=progress,
                server=server if server is not None else current.record.server,
                emulator=emulator if emulator is not None else current.record.emulator,
                recovery_emulator=(
                    recovery_emulator
                    if recovery_emulator is not None
                    else current.record.recovery_emulator
                ),
                serial=serial if serial is not None else current.record.serial,
                recovery_serial=(
                    recovery_serial
                    if recovery_serial is not None
                    else current.record.recovery_serial
                ),
                completion_receipt=current.record.completion_receipt,
                restoration_flushed=flushed,
                shutdown_failure=(shutdown_failure if shutdown_failure is not None else current.record.shutdown_failure),
                server_launcher=server_launcher if server_launcher is not None else current.record.server_launcher,
            )
            self._write_atomic(record)
            return RecoveryRead(RecoveryReadStatus.MATCH, record)

    def mark_complete(self, binding: RecoveryBinding) -> RecoveryRead:
        """Write the durable success receipt only after restoration and shutdown."""
        with file_lock(self.lock_path, timeout=RECOVERY_LOCK_SECONDS):
            current = self._read_unlocked()
            if current.status is not RecoveryReadStatus.VALID or current.record is None:
                return current
            if not _record_matches_binding(current.record, binding):
                return RecoveryRead(RecoveryReadStatus.MISMATCH, current.record)
            if current.record.completion_receipt:
                return RecoveryRead(RecoveryReadStatus.MATCH, current.record)
            if any(
                status is ObligationStatus.PENDING
                for status in current.record.progress.model_dump().values()
            ):
                return RecoveryRead(RecoveryReadStatus.MISMATCH, current.record)
            record = RecoveryRecord(
                owner=current.record.owner,
                expected_generation=current.record.expected_generation,
                folder=current.record.folder,
                request=current.record.request,
                request_digest=current.record.request_digest,
                progress=current.record.progress,
                server=current.record.server,
                emulator=current.record.emulator,
                recovery_emulator=current.record.recovery_emulator,
                serial=current.record.serial,
                recovery_serial=current.record.recovery_serial,
                completion_receipt=True,
                restoration_flushed=current.record.restoration_flushed,
                shutdown_failure=current.record.shutdown_failure,
                server_launcher=current.record.server_launcher,
            )
            self._write_atomic(record)
            return RecoveryRead(RecoveryReadStatus.MATCH, record)

    def _read_unlocked(self) -> RecoveryRead:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicates)
        except FileNotFoundError:
            return RecoveryRead(RecoveryReadStatus.MISSING)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return RecoveryRead(RecoveryReadStatus.CORRUPT)
        try:
            record = record_from_data(data)
        except (KeyError, TypeError, ValueError, AttributeError):
            return RecoveryRead(RecoveryReadStatus.CORRUPT)
        return RecoveryRead(RecoveryReadStatus.VALID, record)

    def _write_atomic(self, record: RecoveryRecord) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix="live-recovery-", suffix=".tmp", dir=self.folder
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(record_to_data(record), handle, sort_keys=True, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _new_record(binding: RecoveryBinding) -> RecoveryRecord:
        restoration = binding.request.restoration
        return RecoveryRecord(
            owner=binding.owner.value,
            expected_generation=binding.expected_generation,
            folder=str(binding.folder.resolve()),
            request=binding.request,
            request_digest=binding.digest,
            progress=RestorationProgress(
                uninstall_package=_initial_status(restoration.uninstall_package),
                rotation=_initial_status(restoration.rotation),
                network_enabled=_initial_status(restoration.network_enabled),
            ),
        )


def _initial_status(value: object) -> ObligationStatus:
    return ObligationStatus.PENDING if value is not None else ObligationStatus.NOT_REQUESTED


def _record_matches_binding(record: RecoveryRecord, binding: RecoveryBinding) -> bool:
    return (
        record.owner == binding.owner.value
        and record.expected_generation == binding.expected_generation
        and record.folder == str(binding.folder.resolve())
        and record.request == binding.request
        and record.request_digest == binding.digest
    )


def _progress_is_safe(record: RecoveryRecord, progress: RestorationProgress) -> bool:
    requested = record.request.restoration
    old_values = record.progress.model_dump()
    new_values = progress.model_dump()
    obligations = {
        "uninstall_package": requested.uninstall_package,
        "rotation": requested.rotation,
        "network_enabled": requested.network_enabled,
    }
    for name, request_value in obligations.items():
        previous = old_values[name]
        current = new_values[name]
        if (request_value is None) != (current is ObligationStatus.NOT_REQUESTED):
            return False
        if previous is ObligationStatus.DONE and current is not ObligationStatus.DONE:
            return False
    return True


