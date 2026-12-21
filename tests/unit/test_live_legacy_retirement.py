"""Synthetic tests for durable, guarded legacy retirement; never touches the real legacy folder."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import psutil
import pytest

from screenshot_tool import live_legacy_retirement_source as source_module
from screenshot_tool import live_legacy_retirement_types as types
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_legacy_retirement import (
    ACTION_ALREADY_RETIRED,
    ACTION_RETIRED,
    LegacyRetirementCoordinator,
)
from screenshot_tool.live_legacy_retirement_proof import LegacyAbsenceProbe
from screenshot_tool.live_legacy_retirement_source import (
    JOURNAL_NAME,
    PROVIDER_METADATA_NAME,
    LegacyRetirementSource,
    SourceObservation,
)
from screenshot_tool.live_legacy_retirement_types import LegacyRetirementCommand
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity

JOURNAL = b'{"schema_version":1,"state":"error"}\n'
METADATA = b'{"port":45678,"token":"t","pid":999999,"reply_timeout":5.0}\n'


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    session = tmp_path / "session"
    session.mkdir()
    (session / JOURNAL_NAME).write_bytes(JOURNAL)
    (session / PROVIDER_METADATA_NAME).write_bytes(METADATA)
    # The authorized tuple names the real folder; synthetic tests rebind it to a temp copy.
    monkeypatch.setattr(types, "LEGACY_FOLDER", str(session.resolve()))
    return session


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
        "probe": LegacyAbsenceProbe(scan_avd=lambda _avd: [], endpoint_available=lambda _host, _port: True),
        "adb_devices": dict,
        "pid_exists": lambda _pid: False,
        "server_processes": lambda _folder: (),
    }
    values.update(changes)
    return LegacyRetirementSource(command(folder), folder, reservations, **values)  # type: ignore[arg-type]


@pytest.fixture
def reservations(tmp_path: Path) -> ReservationStore:
    return ReservationStore(tmp_path / "reservations")


@pytest.fixture
def coordinator(reservations: ReservationStore) -> LegacyRetirementCoordinator:
    return LegacyRetirementCoordinator(reservations, AcquisitionStore.for_reservations(reservations))


def test_success_retires_only_metadata_and_retry_is_idempotent(folder, reservations, coordinator) -> None:
    request = command(folder).request
    first = coordinator.retire(request, source(folder, reservations))
    assert first.action == ACTION_RETIRED
    assert not (folder / PROVIDER_METADATA_NAME).exists()
    assert (folder / JOURNAL_NAME).read_bytes() == JOURNAL
    assert first.receipt.upstream_generation is None
    assert first.receipt.contract == "legacy_owned_retirement"
    second = coordinator.retire(request, source(folder, reservations))
    assert second.action == ACTION_ALREADY_RETIRED
    assert second.receipt == first.receipt


@pytest.mark.parametrize("stage", ["receipt", "metadata"])
def test_interrupted_retirement_finishes_with_same_receipt(folder, reservations, coordinator, stage) -> None:
    request = command(folder).request
    with pytest.raises(RuntimeError, match="injected_interruption"):
        coordinator.retire(request, source(folder, reservations), interrupt_after=stage)
    result = coordinator.retire(request, source(folder, reservations))
    assert result.action == ACTION_RETIRED
    assert not (folder / PROVIDER_METADATA_NAME).exists()


def test_interrupted_removal_tombstone_is_finished(folder, reservations, coordinator) -> None:
    request = command(folder).request
    with pytest.raises(RuntimeError):
        coordinator.retire(request, source(folder, reservations), interrupt_after="receipt")
    tombstone = folder / (PROVIDER_METADATA_NAME + ".retiring")
    (folder / PROVIDER_METADATA_NAME).rename(tombstone)
    assert coordinator.retire(request, source(folder, reservations)).action == ACTION_RETIRED
    assert not tombstone.exists()


def test_replacement_metadata_after_retirement_is_preserved(folder, reservations, coordinator) -> None:
    request = command(folder).request
    coordinator.retire(request, source(folder, reservations))
    replacement = b'{"port":1234,"token":"new","pid":1,"reply_timeout":5.0}\n'
    (folder / PROVIDER_METADATA_NAME).write_bytes(replacement)
    with pytest.raises(ValueError, match="legacy_snapshot_changed"):
        coordinator.retire(request, source(folder, reservations))
    assert (folder / PROVIDER_METADATA_NAME).read_bytes() == replacement


def test_stale_receipt_is_not_reused_for_a_changed_journal(folder, reservations, coordinator) -> None:
    coordinator.retire(command(folder).request, source(folder, reservations))
    changed = b'{"schema_version":1,"state":"error","note":"new"}\n'
    (folder / JOURNAL_NAME).write_bytes(changed)
    fresh = LegacyRetirementSource(command(folder, journal=changed), folder, reservations,
                                   probe=LegacyAbsenceProbe(lambda _avd: [], lambda _host, _port: True),
                                   adb_devices=dict, pid_exists=lambda _pid: False,
                                   server_processes=lambda _folder: ())
    with pytest.raises(ValueError, match="legacy_receipt_stale"):
        coordinator.retire(fresh.command.request, fresh)


def test_replaced_folder_instance_refuses_interrupted_receipt(folder, reservations, coordinator) -> None:
    request = command(folder).request
    with pytest.raises(RuntimeError):
        coordinator.retire(request, source(folder, reservations), interrupt_after="receipt")
    copy = folder.with_name("copy")
    shutil.copytree(folder, copy)
    shutil.rmtree(folder)
    copy.rename(folder)
    with pytest.raises(ValueError, match="legacy_receipt_stale"):
        coordinator.retire(request, source(folder, reservations))
    assert (folder / PROVIDER_METADATA_NAME).read_bytes() == METADATA


def test_change_during_retirement_refuses_before_receipt(folder, reservations, coordinator) -> None:
    real = source(folder, reservations)

    class ChangingSource:
        calls = 0

        def collect(self) -> SourceObservation:
            self.calls += 1
            if self.calls == 2:
                (folder / JOURNAL_NAME).write_bytes(b"{}")
            return real.collect()

        def retire_metadata(self) -> None:
            raise AssertionError("must not remove metadata")

    with pytest.raises(ValueError, match="legacy_snapshot_changed"):
        coordinator.retire(real.command.request, ChangingSource())
    assert (folder / PROVIDER_METADATA_NAME).read_bytes() == METADATA
    assert not any(coordinator.directory.glob("retirement-*.json"))


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("owner", "legacy_ownership_conflict"),
        ("recovery", "legacy_ownership_conflict"),
        ("reservation", "legacy_ownership_conflict"),
        ("pid", "PID"),
        ("adb", "ADB"),
        ("server", "associated process"),
        ("absent", "legacy_metadata_absent"),
    ],
)
def test_conflicts_refuse_without_mutation(folder, reservations, coordinator, change, error) -> None:
    extra: dict[str, object] = {}
    if change == "owner":
        (folder / "live-owner.json").write_text("{}", encoding="utf-8")
    elif change == "recovery":
        (folder / "live-recovery.json").write_text("{}", encoding="utf-8")
    elif change == "reservation":
        reservations.acquire(types.LEGACY_AVD, "a" * 32, "b" * 32, folder)
    elif change == "pid":
        extra["pid_exists"] = lambda _pid: True
    elif change == "adb":
        extra["adb_devices"] = lambda: {"emulator-5554": "offline"}
    elif change == "server":
        # The running test process stands in for a server still serving the legacy folder.
        live = ProcessIdentity(os.getpid(), psutil.Process().create_time(), "")
        extra["server_processes"] = lambda _path: (live,)
    else:
        (folder / PROVIDER_METADATA_NAME).unlink()
    with pytest.raises((ValueError, LiveError), match=error):
        coordinator.retire(command(folder).request, source(folder, reservations, **extra))
    assert (folder / JOURNAL_NAME).read_bytes() == JOURNAL
    assert change == "absent" or (folder / PROVIDER_METADATA_NAME).read_bytes() == METADATA


def test_pending_restoration_refuses(folder, reservations, coordinator) -> None:
    pending = LegacyRetirementSource(command(folder, rotation="portrait"), folder, reservations,
                                     probe=LegacyAbsenceProbe(lambda _avd: [], lambda _host, _port: True),
                                     adb_devices=dict, pid_exists=lambda _pid: False,
                                     server_processes=lambda _folder: ())
    with pytest.raises(ValueError, match="legacy_restoration_pending"):
        coordinator.retire(pending.command.request, pending)


def test_receipt_is_not_an_ordinary_generation_handle(folder, reservations, coordinator) -> None:
    result = coordinator.retire(command(folder).request, source(folder, reservations))
    acquisitions = AcquisitionStore.for_reservations(reservations)
    assert acquisitions.find_generation(result.receipt.owner, "None") is None
    assert not any(acquisitions.directory.glob("acquisition-*.json"))


class _FakeProcess:
    def __init__(self, pid: int, name: str, cmdline: list[str] | None) -> None:
        self.info = {"pid": pid, "create_time": 1.0, "name": name, "cmdline": cmdline}


def test_server_scan_finds_only_servers_of_the_folder(tmp_path, monkeypatch) -> None:
    folder, other = tmp_path / "legacy", tmp_path / "other"
    processes = [
        _FakeProcess(11, "python.exe", ["python", "-m", "screenshot_tool.live_detached",
                                         "--serve", str(folder)]),
        _FakeProcess(12, "python.exe", ["python", "-m", "screenshot_tool.live_detached",
                                         "--serve", str(other)]),
        _FakeProcess(13, "python.exe", None),  # unreadable: cannot be attributed, skipped
    ]
    monkeypatch.setattr(source_module.psutil, "process_iter", lambda _attrs: iter(processes))
    assert source_module.folder_server_processes(folder) == [ProcessIdentity(11, 1.0, "--serve")]


def test_server_scan_fails_closed_when_inventory_is_unreadable(tmp_path, monkeypatch) -> None:
    def denied(_attrs):
        raise psutil.AccessDenied(0)

    monkeypatch.setattr(source_module.psutil, "process_iter", denied)
    with pytest.raises(LiveError, match="inventory is incomplete"):
        source_module.folder_server_processes(tmp_path)
