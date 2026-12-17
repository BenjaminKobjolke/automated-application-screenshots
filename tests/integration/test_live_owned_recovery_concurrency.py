"""Concurrent and interrupted owned recovery scenarios backed only by the fake Android SDK."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest
from android_fake_helpers import (
    install_fake_android,
    release_barrier,
    seed_avd_state,
    wait_for_barrier,
)
from live_detached_helpers import ROOT, call, running, write_config
from live_recovery_helpers import (
    AVD,
    owned_error_session,
    recover,
    recovery_blocked_at_release,
    request_file,
    start_recovery,
)

from screenshot_tool.live_recovery_types import RECOVERY_LOCK_SECONDS


@pytest.fixture
def request_fixture(request):
    """Pass pytest cleanup registration into the fake SDK installer."""
    return request


def wait_for_lock_waiter(process: subprocess.Popen[str], lock: Path, timeout: float = 30.0) -> None:
    """Wait until the process (or the interpreter a venv launcher spawned) has opened the lock."""
    # file_lock opens the lock file immediately before it starts polling for the lock.
    root = psutil.Process(process.pid)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        assert process.poll() is None, process.communicate()
        try:
            candidates = [root, *root.children(recursive=True)]
            if any(Path(item.path) == lock for proc in candidates for item in proc.open_files()):
                return
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            pass
        time.sleep(0.02)
    raise AssertionError(f"process {process.pid} never opened {lock}")


def test_two_recovery_callers_race_without_duplicate_emulator_launches(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    seed_avd_state(state, AVD, packages=["com.example.validation"])
    request_path = request_file(tmp_path, package="com.example.validation")
    monkeypatch.setenv("FAKE_ANDROID_BARRIER_COMMAND", "adb devices")
    first = start_recovery(folder, request_path)
    processes = [first]
    try:
        wait_for_barrier(state, 1)
        second = start_recovery(folder, request_path)
        processes.append(second)
        wait_for_lock_waiter(second, reservations.directory / "owned-cleanup.lock")
        # Hold past the plain lock timeout: recovery must keep waiting for the whole attempt.
        time.sleep(RECOVERY_LOCK_SECONDS + 0.2)
        assert len(list((state / "barrier").glob("*.reached"))) == 1
    finally:
        release_barrier(state)
    results = [process.communicate(timeout=120) for process in processes]
    commands = (state / "calls.log").read_text(encoding="utf-8").splitlines()
    replies = [json.loads(stdout.splitlines()[-1]) for stdout, _stderr in results]

    assert any(process.returncode == 0 for process in processes), results
    assert sum(line.startswith("start ") for line in commands) == 1
    assert sum(reply["reason"] == "owned_resources_cleaned" for reply in replies) == 1
    assert sum(reply["reason"] == "already_recovered" for reply in replies) == 1
    assert reservations.held_avd(AVD) is None
    assert not running(state)


def test_legacy_cleanup_and_start_refuse_while_recovery_is_paused(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    seed_avd_state(state, AVD)
    request_path = request_file(tmp_path)
    monkeypatch.setenv("FAKE_ANDROID_BARRIER_COMMAND", "adb devices")
    recovery = start_recovery(folder, request_path)
    try:
        wait_for_barrier(state, 1)
        cleanup = subprocess.Popen(
            [sys.executable, "-m", "screenshot_tool.main", "--live-stop-owned", str(folder)],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=os.environ.copy(),
        )
        config = write_config(tmp_path, avd=AVD)
        start = call("--config", str(config), "--live-start", str(tmp_path / "other-session"))
    finally:
        release_barrier(state)
    recovery_out, recovery_err = recovery.communicate(timeout=120)
    cleanup_out, cleanup_err = cleanup.communicate(timeout=120)
    calls = (state / "calls.log").read_text(encoding="utf-8")

    assert cleanup.returncode == 0, cleanup_out + cleanup_err
    assert json.loads(cleanup_out.splitlines()[-1])["reason"] in {
        "recovery_in_progress",
        "already_recovered",
    }
    assert json.loads(cleanup_out.splitlines()[-1])["action"] == "noop"
    assert start.returncode == 4, start.stdout + start.stderr
    assert json.loads(start.stdout)["reason"] == "reserved"
    assert recovery.returncode == 0, recovery_out + recovery_err
    assert reservations.held_avd(AVD) is None
    assert sum(line.startswith("start ") for line in calls.splitlines()) == 1


def test_unowned_same_avd_process_and_reused_recorded_identity_are_untouched(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    request_path = request_file(tmp_path)
    env = os.environ.copy()
    unrelated = subprocess.Popen(
        [sys.executable, str(Path(__file__).parents[1] / "fixtures" / "fake_android_sdk.py"),
         "emulator", "-avd", AVD, "-port", "5558"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    marker = state / "running" / "emulator-5558"
    deadline = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert marker.exists()

    reservation_path = reservations.reservation_path(AVD)
    record = json.loads(reservation_path.read_text(encoding="utf-8"))
    record["emulator"] = {"pid": unrelated.pid, "create_time": 1.0, "marker": AVD}
    record["serial"] = "emulator-5558"
    reservation_path.write_text(json.dumps(record), encoding="utf-8")

    result = recover(folder, request_path)

    assert result.returncode == 4
    assert json.loads(result.stdout.splitlines()[-1])["reason"] == "occupied"
    assert unrelated.poll() is None
    assert marker.exists()
    assert len(list((state / "running").glob("emulator-*"))) == 1
    unrelated.terminate()
    unrelated.wait(timeout=5)


def test_interruption_after_launch_and_progress_reuses_the_recorded_emulator(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    seed_avd_state(state, AVD, packages=["com.example.validation"])
    request_path = request_file(tmp_path, package="com.example.validation")
    monkeypatch.setenv("FAKE_ANDROID_BARRIER_COMMAND", "shell sync")
    first = start_recovery(folder, request_path)
    try:
        wait_for_barrier(state, 1)
        first.kill()
        first.communicate(timeout=5)
    finally:
        release_barrier(state)

    monkeypatch.delenv("FAKE_ANDROID_BARRIER_COMMAND")
    retry = recover(folder, request_path)

    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert json.loads(retry.stdout)["reason"] == "owned_resources_cleaned"
    assert reservations.held_avd(AVD) is None
    commands = (state / "calls.log").read_text(encoding="utf-8").splitlines()
    assert sum(line.startswith("start ") for line in commands) == 1
    assert sum("shell pm uninstall com.example.validation" in line for line in commands) == 1


def test_interruption_after_receipt_reconciles_the_held_reservation(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    seed_avd_state(state, AVD)
    request_path = request_file(tmp_path)
    monkeypatch.setenv("FAKE_ANDROID_BARRIER_COMMAND", "emu kill")
    with recovery_blocked_at_release(tmp_path, folder, request_path, state, reservations) as recovery:
        receipt = folder / "live-recovery.json"
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            try:
                if json.loads(receipt.read_text(encoding="utf-8"))["completion_receipt"]:
                    break
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(0.01)
        assert json.loads(receipt.read_text(encoding="utf-8"))["completion_receipt"] is True
        recovery.kill()
        recovery.communicate(timeout=5)

    retry = recover(folder, request_path)

    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert json.loads(retry.stdout)["reason"] == "owned_resources_cleaned"
    assert reservations.held_avd(AVD) is None


def test_reservation_release_failure_keeps_receipt_for_a_safe_retry(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    seed_avd_state(state, AVD)
    request_path = request_file(tmp_path)
    monkeypatch.setenv("FAKE_ANDROID_BARRIER_COMMAND", "emu kill")
    with recovery_blocked_at_release(tmp_path, folder, request_path, state, reservations) as recovery:
        failed_out, failed_err = recovery.communicate(timeout=12)

    assert recovery.returncode == 1, failed_out + failed_err
    assert json.loads(failed_out.splitlines()[-1])["reason"] == "shutdown_unconfirmed"
    assert json.loads((folder / "live-recovery.json").read_text(encoding="utf-8"))[
        "completion_receipt"
    ] is True
    assert reservations.held_avd(AVD) is not None
    retry = recover(folder, request_path)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert reservations.held_avd(AVD) is None
