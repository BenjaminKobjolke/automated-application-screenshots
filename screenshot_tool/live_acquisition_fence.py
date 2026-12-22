"""Operations on one acquisition record while its attempt fence is held."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from screenshot_tool.live_acquisition_records import (
    REASON_ATTEMPT_CONFLICT,
    REASON_ATTEMPT_NOT_RECORDED,
    REASON_FOLDER_CONFLICT,
    REASON_GENERATION_MISMATCH,
    REASON_RESTORATION_UNCONFIRMED,
    REASON_SCOPE_CONFLICT,
    REASON_SERIAL_CONFLICT,
    REASON_STATE_REGRESSION,
    AcquisitionConflict,
    read_record,
    write_record,
)
from screenshot_tool.live_acquisition_types import (
    ACQUISITION_TRANSITIONS,
    AcquisitionBinding,
    AcquisitionRecord,
    AcquisitionState,
    CleanupScope,
    RestorationEvidence,
)
from screenshot_tool.live_ownership import validate_generation

_PROVEN = frozenset({AcquisitionState.SHUTDOWN_PROVEN, AcquisitionState.UPSTREAM_RELEASED})


class FencedAttempt:
    """Record operations valid only while the caller holds the attempt fence."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def begin(self, binding: AcquisitionBinding, upstream_generation: str) -> AcquisitionRecord:
        """Persist intent and the selected generation, or return the identical existing record."""
        validate_generation(upstream_generation)
        current = read_record(self._path)
        if current is not None:
            if current.binding.owner != binding.owner or current.binding.request != binding.request:
                raise AcquisitionConflict(REASON_ATTEMPT_CONFLICT)
            if current.binding.folder != binding.folder:
                raise AcquisitionConflict(REASON_FOLDER_CONFLICT)
            return current
        record = AcquisitionRecord(binding, upstream_generation)
        write_record(self._path, record)
        return record

    def record(self, state: AcquisitionState, *, serial: str | None = None) -> AcquisitionRecord:
        """Advance unresolved progress monotonically; the serial is write-once."""
        current = self.current()
        if state in _PROVEN or state not in ACQUISITION_TRANSITIONS[current.state]:
            # Proof and release are written only through prove_shutdown and confirm_release.
            raise AcquisitionConflict(REASON_STATE_REGRESSION)
        if serial is not None and current.serial not in {None, serial}:
            raise AcquisitionConflict(REASON_SERIAL_CONFLICT)
        updated = replace(current, state=state, serial=serial or current.serial)
        write_record(self._path, updated)
        return updated

    def prove_shutdown(
        self,
        upstream_generation: str,
        scope: CleanupScope,
        restoration: RestorationEvidence | None = None,
    ) -> AcquisitionRecord:
        """Persist proof that the exact generation stopped, before its metadata or reservation go."""
        current = self._exact(upstream_generation)
        if (scope is CleanupScope.RESTORATION) != (
            restoration is not None and restoration.complete
        ):
            raise AcquisitionConflict(REASON_RESTORATION_UNCONFIRMED)
        if current.state in _PROVEN:
            if current.cleanup_scope is not scope or current.restoration != restoration:
                raise AcquisitionConflict(REASON_SCOPE_CONFLICT)
            return current
        if current.state is AcquisitionState.INTENT:
            # The exact generation was stopped, so it had been acquired after the intent write.
            current = self.record(AcquisitionState.ACQUIRED_UNRESOLVED)
        if current.state is not AcquisitionState.ACQUIRED_UNRESOLVED:
            raise AcquisitionConflict(REASON_STATE_REGRESSION)
        proven = replace(
            current,
            state=AcquisitionState.SHUTDOWN_PROVEN,
            cleanup_scope=scope,
            restoration=restoration,
        )
        write_record(self._path, proven)
        return proven

    def confirm_release(
        self,
        upstream_generation: str,
        scope: CleanupScope,
        restoration: RestorationEvidence | None = None,
    ) -> AcquisitionRecord:
        """Durably confirm that the exact proven generation's reservation is released."""
        proven = self.prove_shutdown(upstream_generation, scope, restoration)
        if proven.state is AcquisitionState.UPSTREAM_RELEASED:
            return proven
        released = replace(proven, state=AcquisitionState.UPSTREAM_RELEASED)
        write_record(self._path, released)
        return released

    def current(self) -> AcquisitionRecord:
        current = read_record(self._path)
        if current is None:
            raise AcquisitionConflict(REASON_ATTEMPT_NOT_RECORDED)
        return current

    def _exact(self, upstream_generation: str) -> AcquisitionRecord:
        current = self.current()
        if current.upstream_generation != upstream_generation:
            raise AcquisitionConflict(REASON_GENERATION_MISMATCH)
        return current
