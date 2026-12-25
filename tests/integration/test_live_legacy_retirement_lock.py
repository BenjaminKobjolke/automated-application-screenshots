"""Verify retirement's lifecycle lock against a real fence in another process."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from multiprocessing import get_context
from multiprocessing.connection import Connection
from pathlib import Path
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from legacy_retirement_helpers import METADATA, make_legacy_folder, source

from screenshot_tool import live_legacy_retirement_types as types
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_legacy_retirement import (
    ACTION_RETIRED,
    LegacyRetirementCoordinator,
    LegacyRetirementResult,
)
from screenshot_tool.live_legacy_retirement_source import (
    PROVIDER_METADATA_NAME,
    LegacyRetirementSource,
    SourceObservation,
)
from screenshot_tool.live_reservations import ReservationStore

_BARRIER_SECONDS = 12


@pytest.fixture
def legacy_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LegacyRetirementSource:
    folder = make_legacy_folder(tmp_path / "session", monkeypatch)
    monkeypatch.setattr(types, "LEGACY_AVD", f"retirement-lock-{uuid4().hex}")
    return source(folder, ReservationStore(tmp_path / "reservations"))


@contextmanager
def _pause_retirement(
    real: LegacyRetirementSource,
    *,
    after_observation: int,
) -> Iterator[Future[LegacyRetirementResult]]:
    paused = Event()
    release = Event()
    observations = 0

    def collect() -> SourceObservation:
        nonlocal observations
        observed = real.collect()
        observations += 1
        if observations == after_observation:
            paused.set()
            assert release.wait(2 * _BARRIER_SECONDS), "retirement observation was never released"
        return observed

    observing = Mock(spec=LegacyRetirementSource, wraps=real)
    observing.collect.side_effect = collect
    reservations = real.reservations
    coordinator = LegacyRetirementCoordinator(
        reservations, AcquisitionStore.for_reservations(reservations)
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(coordinator.retire, real.command.request, observing)
        try:
            assert paused.wait(_BARRIER_SECONDS), "retirement did not reach the observation"
            yield result
        finally:
            release.set()


def _try_fence(
    result: Connection,
    reservation_dir: Path,
    avd: str,
    folder: Path,
    claim: bool,
) -> None:
    reservations = ReservationStore(reservation_dir)
    store = AcquisitionStore.for_reservations(reservations)
    owner = "a" * 32
    with result:
        try:
            # One real lock attempt gives a result while the observation is paused.
            with store.fence(reservations, owner, "fence-probe", timeout=0):
                if claim:
                    assert reservations.acquire(avd, owner, "b" * 32, folder) is not None
        except TimeoutError as error:
            result.send(str(error))
        else:
            result.send("entered")


def _probe_child_fence(real: LegacyRetirementSource, *, claim: bool = False) -> str:
    context = get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    worker = context.Process(
        target=_try_fence,
        args=(send, real.reservations.directory, real.command.request.avd, real.folder, claim),
    )
    with receive, send:
        worker.start()
        send.close()
        try:
            assert receive.poll(_BARRIER_SECONDS), "fence child did not report a result"
            result = receive.recv()
            worker.join(2)
            assert worker.exitcode == 0
        finally:
            if worker.is_alive():
                worker.kill()
                worker.join(2)
            worker.close()
    return result


def test_fence_enters_during_preliminary_observation_and_new_claim_blocks_retirement(
    legacy_source: LegacyRetirementSource,
) -> None:
    with _pause_retirement(legacy_source, after_observation=1) as retirement:
        assert _probe_child_fence(legacy_source, claim=True) == "entered"

    with pytest.raises(ValueError, match="legacy_ownership_conflict"):
        retirement.result()
    assert (legacy_source.folder / PROVIDER_METADATA_NAME).read_bytes() == METADATA
    acquisitions = AcquisitionStore.for_reservations(legacy_source.reservations)
    assert not list((acquisitions.directory / "legacy-retirements").glob("retirement-*.json"))


def test_fence_cannot_enter_during_final_observation(legacy_source: LegacyRetirementSource) -> None:
    with _pause_retirement(legacy_source, after_observation=2) as retirement:
        assert _probe_child_fence(legacy_source).endswith("owned-cleanup.lock")

    assert retirement.result().action == ACTION_RETIRED
    assert _probe_child_fence(legacy_source) == "entered"
