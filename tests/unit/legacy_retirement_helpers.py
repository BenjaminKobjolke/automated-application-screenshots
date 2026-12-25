"""Synthetic retirement command, source and server processes shared by the legacy retirement tests."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from screenshot_tool import live_legacy_retirement_servers as servers_module
from screenshot_tool import live_legacy_retirement_types as types
from screenshot_tool.live_legacy_retirement_proof import LegacyAbsenceProbe
from screenshot_tool.live_legacy_retirement_source import LegacyRetirementSource
from screenshot_tool.live_legacy_retirement_types import LegacyRetirementCommand
from screenshot_tool.live_reservations import ReservationStore

JOURNAL = b'{"schema_version":1,"state":"error"}\n'
METADATA = b'{"port":45678,"token":"t","pid":999999,"reply_timeout":5.0}\n'


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def command(folder: Path, *, journal: bytes = JOURNAL, rotation: str | None = None) -> LegacyRetirementCommand:
    return LegacyRetirementCommand.from_json(json.dumps({
        "schema_version": 1,
        "request": {
            "schema_version": 1, "owner": types.LEGACY_OWNER, "app_generation": types.LEGACY_GENERATION,
            "slot": types.LEGACY_SLOT, "folder": str(folder.resolve()), "avd": types.LEGACY_AVD,
            "authorization": types.LEGACY_AUTHORIZATION,
        },
        "attempt_ended": True,
        "restoration": {"complete": True, "app_was_installed": None, "network_enabled": None, "rotation": rotation},
        "journal": {"sha256": _sha(journal), "schema_version": 1, "state": "error",
                    "upstream_handle": None, "acquired_resources": []},
        "provider_metadata_sha256": _sha(METADATA),
    }).encode())


def source(folder: Path, reservations: ReservationStore, **changes: object) -> LegacyRetirementSource:
    values: dict[str, object] = {
        "command": command(folder),
        "probe": LegacyAbsenceProbe(scan_avd=lambda _avd: [], endpoint_available=lambda _host, _port: True),
        "adb_devices": dict,
        "pid_exists": lambda _pid: False,
        "server_processes": lambda _folder: (),
    }
    values.update(changes)
    return LegacyRetirementSource(folder=folder, reservations=reservations, **values)  # type: ignore[arg-type]


class FakeProcess:
    def __init__(
        self, pid: int, cmdline: list[str] | None, created: float | Exception | None = 1.0,
    ) -> None:
        self.info = {"pid": pid, "cmdline": cmdline}
        self.start_time_reads = 0
        self._created = created

    def create_time(self) -> float | None:
        self.start_time_reads += 1
        if isinstance(self._created, Exception):
            raise self._created
        return self._created


def server(pid: int, folder: Path, created: float | Exception | None = 1.0) -> FakeProcess:
    return FakeProcess(
        pid, ["python", "-m", "screenshot_tool.live_detached", "--serve", str(folder)], created,
    )


def list_processes(monkeypatch: pytest.MonkeyPatch, *processes: FakeProcess) -> list[str]:
    """Serve fake processes to the scanner; returns the attributes it requests for all of them."""
    requested: list[str] = []

    def process_iter(attrs: list[str]) -> Iterator[FakeProcess]:
        requested.extend(attrs)
        return iter(processes)

    monkeypatch.setattr(servers_module.psutil, "process_iter", process_iter)
    return requested
