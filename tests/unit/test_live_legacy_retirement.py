"""Synthetic tests for durable, guarded legacy retirement; never touches the real legacy folder."""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import Mock

import psutil
import pytest
from legacy_retirement_helpers import (
    JOURNAL,
    METADATA,
    command,
    list_processes,
    live_server_processes,
    server,
    source,
)

from screenshot_tool import live_legacy_retirement as retirement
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
    LegacyRetirementSource,
)
from screenshot_tool.live_ownership import OWNER_RECORD_NAME
from screenshot_tool.live_recovery_store import RECOVERY_RECORD_NAME
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.live_types import LiveError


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


def test_unauthorized_request_never_collects_or_acquires_locks(
    folder: Path,
    reservations: ReservationStore,
    coordinator: LegacyRetirementCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = command(folder).request.model_copy(update={"slot": types.LEGACY_SLOT + 1})
    uncalled = Mock(side_effect=AssertionError("unauthorized retirement touched evidence"))
    monkeypatch.setattr(reservations, "owned_cleanup_lock", uncalled)
    monkeypatch.setattr(retirement, "file_lock", uncalled)
    unused_source = Mock(spec=LegacyRetirementSource)
    unused_source.collect.side_effect = uncalled

    with pytest.raises(ValueError, match="legacy_authorization_refused"):
        coordinator.retire(request, unused_source)

    assert not unused_source.mock_calls
    uncalled.assert_not_called()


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
        (folder / OWNER_RECORD_NAME).write_text("{}", encoding="utf-8")
    elif change == "recovery":
        (folder / RECOVERY_RECORD_NAME).write_text("{}", encoding="utf-8")
    elif change == "reservation":
        reservations.acquire(types.LEGACY_AVD, "a" * 32, "b" * 32, folder)
    elif change == "pid":
        extra["pid_exists"] = lambda _pid: True
    elif change == "adb":
        extra["adb_devices"] = lambda: {"emulator-5554": "offline"}
    elif change == "server":
        extra["server_processes"] = live_server_processes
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
