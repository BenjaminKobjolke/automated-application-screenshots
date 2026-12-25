"""Concurrent and interrupted owned recovery scenarios backed only by the fake Android SDK."""

from __future__ import annotations

import json
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import pytest
from android_fake_helpers import (
    install_fake_android,
    release_barrier,
    seed_avd_state,
    wait_for_barrier,
)
from live_detached_helpers import call, capture_command, running, write_config
from live_recovery_helpers import (
    AVD,
    owned_error_session,
    recover,
    recovery_args,
    recovery_blocked_at_release,
    request_file,
    start_recovery,
    stop_owned_args,
    wait_for_path,
)

from screenshot_tool.live_recovery_types import RECOVERY_LOCK_SECONDS

_OBSERVE_CLEANUP_LOCK = """
import sys
from pathlib import Path

from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.main import main

contended = Path(sys.argv.pop(1))
original = ReservationStore.owned_cleanup_lock

def observe_contention(store, *, timeout):
    try:
        with original(store, timeout=0):
            raise AssertionError("first recovery did not hold the cleanup lock")
    except TimeoutError:
        contended.touch()
    return original(store, timeout=timeout)

ReservationStore.owned_cleanup_lock = observe_contention
raise SystemExit(main())
"""


@pytest.fixture
def request_fixture(request):
    """Pass pytest cleanup registration into the fake SDK installer."""
    return request


def test_two_recovery_callers_race_without_duplicate_emulator_launches(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    seed_avd_state(state, AVD, packages=["com.example.validation"])
    request_path = request_file(tmp_path, package="com.example.validation")
    monkeypatch.setenv("FAKE_ANDROID_BARRIER_COMMAND", "adb devices")
    args = recovery_args(folder, request_path)
    contended = tmp_path / "cleanup-lock.contended"
    waiter_args = [sys.executable, "-c", _OBSERVE_CLEANUP_LOCK, str(contended), *args[3:]]
    with capture_command(args) as first, ExitStack() as children:
        try:
            wait_for_barrier(state, 1)
            second = children.enter_context(capture_command(waiter_args))
            wait_for_path(contended)
            # Hold past the plain lock timeout: recovery has to wait for the whole attempt.
            time.sleep(RECOVERY_LOCK_SECONDS + 0.2)
            assert second.process.poll() is None, second.result()
            assert len(list((state / "barrier").glob("*.reached"))) == 1
        finally:
            release_barrier(state)
        results = [first.result(), second.result()]
    commands = (state / "calls.log").read_text(encoding="utf-8").splitlines()
    replies = [json.loads(result.stdout.splitlines()[-1]) for result in results]

    assert any(result.returncode == 0 for result in results), results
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
    with (
        capture_command(recovery_args(folder, request_path)) as recovery_cli,
        ExitStack() as children,
    ):
        try:
            wait_for_barrier(state, 1)
            cleanup_cli = children.enter_context(capture_command(stop_owned_args(folder)))
            config = write_config(tmp_path, avd=AVD)
            start = call(
                "--config",
                str(config),
                "--live-start",
                str(tmp_path / "other-session"),
                timeout=20,
            )
        finally:
            release_barrier(state)
        recovery = recovery_cli.result()
        cleanup = cleanup_cli.result()
    calls = (state / "calls.log").read_text(encoding="utf-8")

    assert cleanup.returncode == 0, cleanup.stdout + cleanup.stderr
    assert json.loads(cleanup.stdout.splitlines()[-1])["reason"] in {
        "recovery_in_progress",
        "already_recovered",
    }
    assert json.loads(cleanup.stdout.splitlines()[-1])["action"] == "noop"
    assert start.returncode == 4, start.stdout + start.stderr
    assert json.loads(start.stdout)["reason"] == "reserved"
    assert recovery.returncode == 0, recovery.stdout + recovery.stderr
    assert reservations.held_avd(AVD) is None
    assert sum(line.startswith("start ") for line in calls.splitlines()) == 1


def test_unowned_same_avd_process_and_reused_recorded_identity_are_untouched(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    request_path = request_file(tmp_path)
    emulator_args = [
        sys.executable,
        str(Path(__file__).parents[1] / "fixtures" / "fake_android_sdk.py"),
        "emulator",
        "-avd",
        AVD,
        "-port",
        "5558",
    ]
    with capture_command(emulator_args) as unrelated:
        marker = state / "running" / "emulator-5558"
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert marker.exists()

        reservation_path = reservations.reservation_path(AVD)
        record = json.loads(reservation_path.read_text(encoding="utf-8"))
        record["emulator"] = {"pid": unrelated.process.pid, "create_time": 1.0, "marker": AVD}
        record["serial"] = "emulator-5558"
        reservation_path.write_text(json.dumps(record), encoding="utf-8")

        result = recover(folder, request_path)

        assert result.returncode == 4
        assert json.loads(result.stdout.splitlines()[-1])["reason"] == "occupied"
        assert unrelated.process.poll() is None
        assert marker.exists()
        assert len(list((state / "running").glob("emulator-*"))) == 1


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
