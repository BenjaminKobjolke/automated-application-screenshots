"""Shared setup for the fake-SDK owned recovery integration tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from android_fake_helpers import release_barrier, wait_for_barrier
from live_detached_helpers import ROOT

from screenshot_tool.live_ownership import OWNER_ENV, RESERVATION_DIR_ENV, OwnedSession
from screenshot_tool.live_reservations import ReservationState, ReservationStore

OWNER = "recovery-test-owner"
GENERATION = "recovery-generation-a"
AVD = f"Tickets_Recovery_{uuid4().hex}"


def owned_error_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, ReservationStore]:
    folder = tmp_path / "owned-session"
    reservations = ReservationStore(tmp_path / "reservations")
    monkeypatch.setenv(OWNER_ENV, OWNER)
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_GENERATION", GENERATION)
    monkeypatch.setenv(RESERVATION_DIR_ENV, str(reservations.directory))
    assert reservations.acquire(AVD, OWNER, GENERATION, folder) is not None
    assert OwnedSession(OWNER, GENERATION, AVD, folder).create_owner_record()
    assert reservations.update(AVD, GENERATION, state=ReservationState.ERROR, ready=False)
    return folder, reservations


def recovery_args(folder: Path, request: Path, generation: str = GENERATION) -> list[str]:
    return [
        sys.executable,
        "-m",
        "screenshot_tool.main",
        "--live-recover-owned",
        str(folder),
        "--expected-generation",
        generation,
        "--restore-request",
        str(request),
    ]


def start_recovery(folder: Path, request: Path) -> subprocess.Popen[str]:
    """Start a recovery subprocess that inherits the test's current environment."""
    return subprocess.Popen(
        recovery_args(folder, request),
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )


def recover(
    folder: Path, request: Path, generation: str = GENERATION
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        recovery_args(folder, request, generation),
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env=os.environ.copy(),
    )


def stop_owned_args(
    folder: Path,
    *,
    request: Path | None = None,
    generation: str | None = None,
) -> list[str]:
    """Build the compatibility stop command with optional first-recovery evidence."""
    arguments = [sys.executable, "-m", "screenshot_tool.main", "--live-stop-owned", str(folder)]
    if generation is not None:
        arguments.extend(("--expected-generation", generation))
    if request is not None:
        arguments.extend(("--restore-request", str(request)))
    return arguments


def stop_owned(
    folder: Path,
    *,
    request: Path | None = None,
    generation: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one stop-owned CLI call in the current test's isolated environment."""
    return subprocess.run(
        stop_owned_args(folder, request=request, generation=generation),
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env=os.environ.copy(),
    )


def request_file(
    tmp_path: Path, *, package: str | None = None, all_null: bool = False
) -> Path:
    path = tmp_path / "restore.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "avd": AVD,
                "restoration": {
                    "uninstall_package": package,
                    "rotation": None if all_null else {
                        "accelerometer_rotation": "1",
                        "user_rotation": "0",
                    },
                    "network_enabled": None if all_null else True,
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def wait_for_path(path: Path, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert path.exists(), f"expected synchronization file was not created: {path.name}"


def hold_reservation_lock(
    tmp_path: Path, lock_path: Path
) -> tuple[subprocess.Popen[str], Path, Path]:
    ready = tmp_path / "reservation-lock.ready"
    release = tmp_path / "reservation-lock.release"
    code = (
        "import time\n"
        "from pathlib import Path\n"
        "from screenshot_tool.file_lock import file_lock\n"
        f"with file_lock(Path({str(lock_path)!r}), timeout=20):\n"
        f"    Path({str(ready)!r}).touch()\n"
        f"    deadline = time.monotonic() + 20\n"
        f"    while not Path({str(release)!r}).exists() and time.monotonic() < deadline:\n"
        "        time.sleep(0.02)\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", code],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return process, ready, release


@contextmanager
def recovery_blocked_at_release(
    tmp_path: Path, folder: Path, request: Path, state: Path, reservations: ReservationStore
) -> Iterator[subprocess.Popen[str]]:
    """Start recovery, pass its paused barrier, and hold the reservation lock so release waits."""
    recovery = start_recovery(folder, request)
    holder = None
    try:
        wait_for_barrier(state, 1)
        holder, holder_ready, holder_release = hold_reservation_lock(
            tmp_path, reservations.reservation_path(AVD).with_suffix(".lock")
        )
        wait_for_path(holder_ready)
        release_barrier(state)
        yield recovery
    finally:
        release_barrier(state)
        if holder is not None:
            holder_release.touch()
            holder.communicate(timeout=5)
