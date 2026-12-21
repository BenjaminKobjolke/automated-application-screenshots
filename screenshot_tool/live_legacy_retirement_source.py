"""Fresh read-only source observations and exact stale-metadata removal for legacy retirement.

Every method runs under the coordinator's lifecycle lock. Observations never delete anything;
only `retire_metadata` removes the one provider session file, and only while its bytes still
match the digest the adapter pinned.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from screenshot_tool.android_emulator_runtime import adb_device_states
from screenshot_tool.android_sdk import find_sdk_program
from screenshot_tool.live_acquisition_types import FolderInstance
from screenshot_tool.live_legacy_retirement_proof import AbsenceInventory, LegacyAbsenceProbe
from screenshot_tool.live_legacy_retirement_types import (
    LegacyRetirementCommand,
    LegacyRetirementEvidence,
)
from screenshot_tool.live_ownership import OWNER_RECORD_NAME
from screenshot_tool.live_recovery_store import RECOVERY_RECORD_NAME
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.live_session_file import SessionFile
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity

JOURNAL_NAME = "shared-session.json"
PROVIDER_METADATA_NAME = "live-session.json"
_TOMBSTONE_SUFFIX = ".retiring"
_LOCAL_HOST = "127.0.0.1"
# The detached server runs as `python -m screenshot_tool.live_detached --serve <folder>`.
_SERVE_FLAG = "--serve"


@dataclass(frozen=True)
class SourceObservation:
    """One fresh observation; `pins` are the identities a receipt is bound to."""

    evidence: LegacyRetirementEvidence
    folder: FolderInstance
    journal_sha256: str
    provider_metadata_sha256: str
    provider_present: bool

    def pins(self) -> dict[str, object]:
        return {
            "folder": self.folder.to_mapping(),
            "journal_sha256": self.journal_sha256,
            "provider_metadata_sha256": self.provider_metadata_sha256,
        }


def _adb_devices() -> Mapping[str, str]:
    adb = find_sdk_program("adb", "platform-tools", os.environ)
    return adb_device_states(subprocess, adb)  # type: ignore[arg-type]


def folder_server_processes(folder: Path) -> list[ProcessIdentity]:
    """Find every live-session server whose command line serves `folder`."""
    target = _normalized(folder)
    identities: list[ProcessIdentity] = []
    try:
        for process in psutil.process_iter(["pid", "create_time", "cmdline"]):
            command, created = process.info["cmdline"], process.info["create_time"]
            # shortcut: an unreadable command line (elevated or foreign process) is skipped, since
            # unrelated elevated Python processes would otherwise block every retirement; servers
            # this tool starts run as the caller and stay readable. Upgrade if servers run elevated.
            if not command or _SERVE_FLAG not in command:
                continue
            index = command.index(_SERVE_FLAG)
            if index + 1 < len(command) and _normalized(Path(command[index + 1])) == target:
                if created is None:
                    raise LiveError("legacy resource inventory is incomplete")
                identities.append(ProcessIdentity(process.info["pid"], created, _SERVE_FLAG))
    except psutil.Error as error:
        raise LiveError("legacy resource inventory is incomplete") from error
    return identities


def _normalized(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


@dataclass
class LegacyRetirementSource:
    """Collect current evidence for the folder named on the command line."""

    command: LegacyRetirementCommand
    folder: Path
    reservations: ReservationStore
    probe: LegacyAbsenceProbe = field(default_factory=LegacyAbsenceProbe)
    adb_devices: Callable[[], Mapping[str, str]] = _adb_devices
    pid_exists: Callable[[int], bool] = psutil.pid_exists
    server_processes: Callable[[Path], Sequence[ProcessIdentity]] = folder_server_processes

    @property
    def _metadata(self) -> Path:
        return self.folder / PROVIDER_METADATA_NAME

    @property
    def _tombstone(self) -> Path:
        return self.folder / (PROVIDER_METADATA_NAME + _TOMBSTONE_SUFFIX)

    def collect(self) -> SourceObservation:
        """Re-read folder instance, journal bytes, provider metadata, claims and resources."""
        command = self.command
        instance = FolderInstance.capture(self.folder)
        if instance.path != str(Path(command.request.folder).resolve()):
            raise ValueError("legacy_folder_mismatch")
        if _digest(self.folder / JOURNAL_NAME) != command.journal.sha256:
            raise ValueError("legacy_snapshot_changed")
        provider_digest = self._provider_digest()
        if provider_digest is not None and provider_digest != command.provider_metadata_sha256:
            raise ValueError("legacy_snapshot_changed")
        session = SessionFile.read(self.folder) if self._metadata.exists() else None
        # A tombstone only exists after a prepared receipt, when absence was already proven.
        evidence = self._evidence(instance, corrupt=self._metadata.exists() and session is None)
        self._prove_absent(session)
        return SourceObservation(
            evidence, instance, command.journal.sha256,
            command.provider_metadata_sha256, provider_digest is not None,
        )

    def retire_metadata(self) -> None:
        """Remove only the pinned stale provider metadata; a replacement is restored and refused."""
        if self._metadata.exists():
            os.replace(self._metadata, self._tombstone)
        if not self._tombstone.exists():
            return
        if _digest(self._tombstone) != self.command.provider_metadata_sha256:
            if not self._metadata.exists():
                os.replace(self._tombstone, self._metadata)
            raise ValueError("legacy_snapshot_changed")
        self._tombstone.unlink()

    def _provider_digest(self) -> str | None:
        current, tombstone = _digest(self._metadata), _digest(self._tombstone)
        if current is not None and tombstone is not None:
            raise ValueError("legacy_evidence_corrupt")
        return current if current is not None else tombstone

    def _evidence(self, instance: FolderInstance, *, corrupt: bool) -> LegacyRetirementEvidence:
        command = self.command
        snapshot = command.snapshot()
        restoration = command.restoration
        pending = any(value is not None for value in (
            restoration.app_was_installed, restoration.network_enabled, restoration.rotation,
        ))
        try:
            reservations = self.reservations.list()
        except (OSError, ValueError):
            corrupt, reservations = True, []
        return LegacyRetirementEvidence(
            authorization=command.request.authorization,
            attempt_ended=command.attempt_ended,
            restoration_complete=restoration.complete and not pending,
            journal_before=snapshot,
            journal_after=snapshot,
            provider_before=snapshot,
            provider_after=snapshot,
            declaration_complete=restoration.complete,
            reservation_conflict=any(
                item.avd == command.request.avd or item.folder == instance.path for item in reservations
            ),
            owner_conflict=(self.folder / OWNER_RECORD_NAME).exists(),
            recovery_conflict=(self.folder / RECOVERY_RECORD_NAME).exists(),
            corrupt_evidence=corrupt,
        )

    def _prove_absent(self, session: SessionFile | None) -> None:
        # Without a create time a live PID cannot be told apart from reuse, so any live PID refuses.
        if session is not None and self.pid_exists(session.pid):
            raise LiveError("legacy bridge PID is present or reused")
        try:
            devices = dict(self.adb_devices())
        except (OSError, subprocess.SubprocessError) as error:
            raise LiveError("legacy resource inventory is incomplete") from error
        # Every probe above raised on failure, so the inventory is complete here. Any listed ADB
        # device refuses, so no serial-to-AVD mapping is needed; the probe scans same-AVD emulators.
        self.probe.prove_absent(self.command.request.avd, AbsenceInventory(
            attempt_ended=self.command.attempt_ended,
            bridge=None,
            endpoint=None if session is None else (_LOCAL_HOST, session.port),
            associated_processes=tuple(self.server_processes(self.folder)),
            avd_processes=(),
            adb_devices=devices,
            avd_for_serial={},
            inventory_complete=True,
        ))


def _digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None
