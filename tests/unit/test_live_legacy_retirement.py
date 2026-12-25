"""Synthetic tests for durable, guarded legacy retirement; never touches the real legacy folder."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import psutil
import pytest
from legacy_retirement_helpers import JOURNAL, METADATA, command, list_processes, server, source

from screenshot_tool import live_legacy_retirement_types as types
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_legacy_retirement import (
    ACTION_ALREADY_RETIRED,
    ACTION_RETIRED,
    LegacyRetirementCoordinator,
)
from screenshot_tool.live_legacy_retirement_servers import folder_server_processes
from screenshot_tool.live_legacy_retirement_source import (
    JOURNAL_NAME,
    PROVIDER_METADATA_NAME,
    SourceObservation,
)
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    session = tmp_path / "session"
    session.mkdir()
    (session / JOURNAL_NAME).write_bytes(JOURNAL)
    (session / PROVIDER_METADATA_NAME).write_bytes(METADATA)
    # The authorized tuple names the real folder; synthetic tests rebind it to a temp copy.
    monkeypatch.setattr(types, "LEGACY_FOLDER", str(session.resolve()))
    return session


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
    fresh = source(folder, reservations, command=command(folder, journal=changed))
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
    pending = source(folder, reservations, command=command(folder, rotation="portrait"))
    with pytest.raises(ValueError, match="legacy_restoration_pending"):
        coordinator.retire(pending.command.request, pending)


def test_receipt_is_not_an_ordinary_generation_handle(folder, reservations, coordinator) -> None:
    result = coordinator.retire(command(folder).request, source(folder, reservations))
    acquisitions = AcquisitionStore.for_reservations(reservations)
    assert acquisitions.find_generation(result.receipt.owner, "None") is None
    assert not any(acquisitions.directory.glob("acquisition-*.json"))


def test_unreadable_server_start_time_refuses_without_mutation(
    folder, reservations, coordinator, monkeypatch,
) -> None:
    list_processes(monkeypatch, server(11, folder, psutil.AccessDenied(11)))
    scanning = source(folder, reservations, server_processes=folder_server_processes)
    with pytest.raises(LiveError, match="inventory is incomplete"):
        coordinator.retire(scanning.command.request, scanning)
    assert (folder / JOURNAL_NAME).read_bytes() == JOURNAL
    assert (folder / PROVIDER_METADATA_NAME).read_bytes() == METADATA
    assert not any(coordinator.directory.glob("retirement-*.json"))
