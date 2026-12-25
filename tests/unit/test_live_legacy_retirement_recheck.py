"""Tests that retirement repeats its full evidence check under both locks before the receipt."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from legacy_retirement_helpers import METADATA, live_server_processes, source

from screenshot_tool import live_legacy_retirement as retirement
from screenshot_tool import live_legacy_retirement_types as types
from screenshot_tool.live_legacy_retirement import (
    ACTION_ALREADY_RETIRED,
    ACTION_RETIRED,
    LegacyRetirementCoordinator,
)
from screenshot_tool.live_legacy_retirement_source import (
    JOURNAL_NAME,
    PROVIDER_METADATA_NAME,
    LegacyRetirementSource,
    SourceObservation,
)
from screenshot_tool.live_ownership import OWNER_RECORD_NAME
from screenshot_tool.live_recovery_store import RECOVERY_RECORD_NAME
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.live_types import LiveError


def test_preliminary_collection_precedes_locks_and_final_work_holds_both(
    folder: Path,
    reservations: ReservationStore,
    coordinator: LegacyRetirementCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = source(folder, reservations)
    held: list[str] = []
    events: list[tuple[str, tuple[str, ...]]] = []

    @contextmanager
    def track_lock(name: str) -> Iterator[None]:
        held.append(name)
        try:
            yield
        finally:
            assert held.pop() == name

    original_write = retirement.write_receipt

    def write(path: Path, receipt: retirement.LegacyRetirementReceipt, *, stage: str) -> None:
        events.append((stage, tuple(held)))
        original_write(path, receipt, stage=stage)

    def collect() -> SourceObservation:
        events.append(("collect", tuple(held)))
        return real.collect()

    def remove() -> None:
        events.append(("remove", tuple(held)))
        real.retire_metadata()

    monkeypatch.setattr(reservations, "owned_cleanup_lock", lambda: track_lock("lifecycle"))
    monkeypatch.setattr(retirement, "file_lock", lambda _path: track_lock("receipt"))
    monkeypatch.setattr(retirement, "write_receipt", write)
    tracked = Mock(spec=LegacyRetirementSource)
    tracked.collect.side_effect = collect
    tracked.retire_metadata.side_effect = remove

    assert coordinator.retire(real.command.request, tracked).action == ACTION_RETIRED
    locked = ("lifecycle", "receipt")
    assert events == [
        ("collect", ()),
        ("collect", locked),
        ("prepared", locked),
        ("remove", locked),
        ("retired", locked),
    ]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("journal", "legacy_snapshot_changed"),
        ("provider", "legacy_snapshot_changed"),
        ("folder", "legacy_snapshot_changed"),
        ("reservation", "legacy_ownership_conflict"),
        ("owner", "legacy_ownership_conflict"),
        ("recovery", "legacy_ownership_conflict"),
        ("pid", "PID"),
        ("adb", "ADB"),
        ("server", "associated process"),
        ("absent", "legacy_metadata_absent"),
    ],
)
def test_change_during_retirement_refuses_before_receipt(
    folder: Path,
    reservations: ReservationStore,
    coordinator: LegacyRetirementCoordinator,
    change: str,
    error: str,
) -> None:
    real = source(folder, reservations)
    metadata = folder / PROVIDER_METADATA_NAME
    replacement = b"{}"

    def collect_after_change() -> SourceObservation:
        if change == "journal":
            (folder / JOURNAL_NAME).write_bytes(replacement)
        elif change == "provider":
            metadata.write_bytes(replacement)
        elif change == "folder":
            folder.rename(folder.with_name("original"))
            shutil.copytree(folder.with_name("original"), folder)
        elif change == "reservation":
            reservations.acquire(types.LEGACY_AVD, "a" * 32, "b" * 32, folder)
        elif change == "owner":
            (folder / OWNER_RECORD_NAME).write_bytes(replacement)
        elif change == "recovery":
            (folder / RECOVERY_RECORD_NAME).write_bytes(replacement)
        elif change == "pid":
            real.pid_exists = lambda _pid: True
        elif change == "adb":
            real.adb_devices = lambda: {"emulator-5554": "offline"}
        elif change == "server":
            real.server_processes = live_server_processes
        elif change == "absent":
            metadata.unlink()
        return real.collect()

    changing = Mock(spec=LegacyRetirementSource)
    observations = iter((real.collect, collect_after_change))
    changing.collect.side_effect = lambda: next(observations)()

    with pytest.raises((ValueError, LiveError), match=error):
        coordinator.retire(real.command.request, changing)

    changing.retire_metadata.assert_not_called()
    assert not any(coordinator.directory.glob("retirement-*.json"))
    if change == "absent":
        assert not metadata.exists()
    else:
        assert metadata.read_bytes() == (replacement if change == "provider" else METADATA)


def test_second_caller_resumes_from_receipt_written_after_its_preliminary_observation(
    folder: Path,
    reservations: ReservationStore,
    coordinator: LegacyRetirementCoordinator,
) -> None:
    real = source(folder, reservations)
    preliminary_collected = Event()
    first_finished = Event()
    presence: list[bool] = []

    def collect() -> SourceObservation:
        observed = real.collect()
        presence.append(observed.provider_present)
        if len(presence) == 1:
            preliminary_collected.set()
            assert first_finished.wait(10), "first retirement did not finish"
        return observed

    waiting = Mock(spec=LegacyRetirementSource)
    waiting.collect.side_effect = collect
    with ThreadPoolExecutor(max_workers=1) as pool:
        second = pool.submit(coordinator.retire, real.command.request, waiting)
        try:
            assert preliminary_collected.wait(10), "second retirement did not observe metadata"
            first = coordinator.retire(real.command.request, real)
        finally:
            first_finished.set()
        resumed = second.result(timeout=10)

    assert presence == [True, False]
    assert first.action == ACTION_RETIRED
    assert resumed.action == ACTION_ALREADY_RETIRED
    assert resumed.receipt == first.receipt
    waiting.retire_metadata.assert_not_called()
