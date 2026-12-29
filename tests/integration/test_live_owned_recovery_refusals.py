"""Refusal and device-inventory scenarios for owned recovery."""

from __future__ import annotations

import json

import pytest
from android_fake_helpers import (
    install_fake_android,
    release_barrier,
    seed_avd_state,
    wait_for_barrier,
)
from live_detached_helpers import capture_command, running
from live_recovery_helpers import (
    AVD,
    OWNER,
    owned_error_session,
    recover,
    recovery_args,
    request_file,
)

from screenshot_tool.live_ownership import OWNER_ENV


@pytest.fixture
def request_fixture(request):
    """Pass pytest cleanup registration into the fake SDK installer."""
    return request


def test_stopped_serial_does_not_skip_pending_uninstall(tmp_path, monkeypatch, request_fixture):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    disk = seed_avd_state(state, AVD, packages=["com.example.validation"])
    request_path = request_file(tmp_path, package="com.example.validation")
    monkeypatch.setenv("FAKE_ANDROID_BARRIER_COMMAND", "shutdown disk write")

    with capture_command(recovery_args(folder, request_path)) as recovery:
        try:
            wait_for_barrier(state, 1)
            assert running(state), "the emulator disappeared before saving its disk state"
            assert reservations.held_avd(AVD) is not None
        finally:
            release_barrier(state)
        result = recovery.result(timeout=15)

    assert result.returncode == 0, result.stdout + result.stderr
    assert reservations.held_avd(AVD) is None
    assert json.loads((disk / "packages.json").read_text(encoding="utf-8")) == []
    calls = (state / "calls.log").read_text(encoding="utf-8")
    assert f"start {AVD} emulator-" in calls
    assert "shell pm uninstall com.example.validation" in calls


@pytest.mark.parametrize(
    ("device_state", "reason"),
    [("offline", "device_offline"), ("unreadable", "device_inventory_unreadable")],
)
def test_offline_or_unreadable_device_inventory_keeps_the_claim(
    tmp_path, monkeypatch, request_fixture, device_state, reason
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    request_path = request_file(tmp_path)
    if device_state == "offline":
        running_dir = state / "running"
        running_dir.mkdir()
        (running_dir / "emulator-5554").write_text(
            json.dumps({"avd": AVD, "pid": 999999}), encoding="utf-8"
        )
        devices = state / "devices"
        devices.mkdir()
        (devices / "emulator-5554.state").write_text("offline", encoding="utf-8")
    else:
        monkeypatch.setenv("FAKE_ANDROID_FAIL_COMMAND", "adb devices")
        monkeypatch.setenv("FAKE_ANDROID_FAIL_ALWAYS", "1")

    result = recover(folder, request_path)

    assert result.returncode == 1, result.stdout + result.stderr
    assert json.loads(result.stdout)["reason"] == reason
    assert reservations.held_avd(AVD) is not None
    assert "start " not in (state / "calls.log").read_text(encoding="utf-8")


def test_foreign_owner_and_manual_session_are_refused_without_device_effects(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, _reservations = owned_error_session(tmp_path, monkeypatch)
    request_path = request_file(tmp_path, all_null=True)
    monkeypatch.setenv(OWNER_ENV, "different-owner")

    foreign = recover(folder, request_path)

    assert foreign.returncode == 4
    assert json.loads(foreign.stdout)["reason"] == "not_owner"
    assert not (state / "calls.log").exists()

    manual = tmp_path / "manual-session"
    from screenshot_tool.live_control import SessionFile

    SessionFile(12345, "test-control-token", 123, 1.0).write(manual)
    monkeypatch.setenv(OWNER_ENV, OWNER)
    manual_result = recover(manual, request_path)

    assert manual_result.returncode == 4
    assert json.loads(manual_result.stdout)["reason"] == "ordinary_session"
    assert not (state / "calls.log").exists()
