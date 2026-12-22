"""Tests for the machine-wide AVD reservation registry."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import psutil

from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.process_tree import ProcessIdentity


def store_at(tmp_path: Path) -> ReservationStore:
    return ReservationStore(tmp_path)


def test_exclusive_acquire_allows_one_thread_winner(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    barrier = threading.Barrier(8)
    winners: list[object] = []

    def acquire(index: int) -> None:
        barrier.wait()
        reservation = store.acquire("Pixel_9_Demos", f"owner-{index}", f"generation-{index}", tmp_path / str(index))
        if reservation is not None:
            winners.append(reservation)

    threads = [threading.Thread(target=acquire, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert all(not thread.is_alive() for thread in threads)
    assert len(winners) == 1


def test_subprocesses_racing_for_one_avd_have_one_winner(tmp_path: Path) -> None:
    store_dir = tmp_path / "reservations"
    ready_dir = tmp_path / "ready"
    ready_dir.mkdir()
    script = """
import sys, time
from pathlib import Path
from screenshot_tool.live_reservations import ReservationStore
root, index, ready = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
store = ReservationStore(root)
(ready / index).touch()
while len(list(ready.iterdir())) < 8:
    time.sleep(0.01)
result = store.acquire('Pixel_9_Demos', f'owner-{index}', f'generation-{index}', root / index)
print('WIN' if result else 'LOSE')
"""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(store_dir), str(index), str(ready_dir)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={**os.environ, "PYTHONPATH": str(Path.cwd())},
        )
        for index in range(8)
    ]
    results = [process.communicate(timeout=10) for process in processes]

    assert [process.returncode for process in processes] == [0] * 8
    assert sum(stdout.strip() == "WIN" for stdout, _ in results) == 1


def test_wrong_generation_cannot_update_or_release(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    held = store.acquire("Pixel_9_Demos", "owner", "generation-a", tmp_path / "session")
    assert held is not None

    assert store.update("Pixel_9_Demos", "generation-b", state=ReservationState.READY) is False
    assert store.release("Pixel_9_Demos", "generation-b") is False
    current = store.held_avd("Pixel_9_Demos")
    assert current is not None
    assert current.generation == "generation-a"
    assert current.state is ReservationState.STARTING


def test_corrupt_file_is_held_as_error_not_free(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    path = store.reservation_path("Pixel_9_Demos")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")

    held = store.held_avd("Pixel_9_Demos")
    assert held is not None
    assert held.avd == "Pixel_9_Demos"
    assert held.state is ReservationState.ERROR
    assert store.acquire("Pixel_9_Demos", "other", "generation", tmp_path / "other") is None


def test_two_slots_overridden_to_same_avd_collide(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    first = store.acquire("Pixel_9_Isolated", "owner-a", "generation-a", tmp_path / "slot-1")
    second = store.acquire("Pixel_9_Isolated", "owner-b", "generation-b", tmp_path / "slot-2")

    assert first is not None
    assert second is None
    assert len(store.list()) == 1


def test_update_and_release_are_generation_scoped(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    held = store.acquire("Pixel_9_Demos", "owner", "generation-a", tmp_path / "session")
    assert held is not None

    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.READY, ready=True)
    ready = store.held_avd("Pixel_9_Demos")
    assert ready is not None and ready.ready
    assert store.release("Pixel_9_Demos", "generation-a")
    assert store.held_avd("Pixel_9_Demos") is None


def test_stopping_reservation_rejects_resource_and_ready_updates(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    assert store.acquire("Pixel_9_Demos", "owner", "generation-a", tmp_path / "session")
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.STOPPING, ready=False)

    assert not store.update("Pixel_9_Demos", "generation-a", emulator=ProcessIdentity(1, 1.0, "emulator"))
    assert not store.update("Pixel_9_Demos", "generation-a", server=ProcessIdentity(2, 1.0, "server"))
    assert not store.update("Pixel_9_Demos", "generation-a", serial="emulator-5554")
    assert not store.update("Pixel_9_Demos", "generation-a", state=ReservationState.READY, ready=True)
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.STOPPING, ready=False)
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False)

    held = store.held_avd("Pixel_9_Demos")
    assert held is not None and held.emulator is None and held.serial is None


def test_reservation_file_is_machine_readable(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    reservation = store.acquire("Pixel_9_Demos", "owner", "generation", tmp_path / "session")
    assert reservation is not None
    data = json.loads(store.reservation_path("Pixel_9_Demos").read_text(encoding="utf-8"))
    assert data["owner"] == "owner"
    assert data["generation"] == "generation"


def test_launcher_identity_is_optional_and_round_trips(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    assert store.acquire("Pixel_9_Demos", "owner", "generation-a", tmp_path / "session")
    launcher = ProcessIdentity(120, 10.5, "screenshot_tool.live_detached")

    assert store.update("Pixel_9_Demos", "generation-a", launcher=launcher)
    current = store.held_avd("Pixel_9_Demos")
    assert current is not None
    assert current.launcher == launcher

    path = store.reservation_path("Pixel_9_Demos")
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("launcher")
    path.write_text(json.dumps(data), encoding="utf-8")
    legacy = store.held_avd("Pixel_9_Demos")
    assert legacy is not None
    assert legacy.launcher is None


def test_process_identity_requires_same_start_time_and_command_marker() -> None:
    process = psutil.Process(os.getpid())
    marker = process.cmdline()[0]
    identity = ProcessIdentity.capture(os.getpid(), marker)

    assert identity.is_alive_match()
    assert not ProcessIdentity(identity.pid, identity.create_time + 1, marker).is_alive_match()
    assert not ProcessIdentity(identity.pid, identity.create_time, "marker-not-in-command").is_alive_match()
