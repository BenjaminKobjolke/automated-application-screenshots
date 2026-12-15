"""Subprocess recovery scenarios backed only by the fake Android SDK."""

from __future__ import annotations

import json

import pytest
from android_fake_helpers import install_fake_android, seed_avd_state
from live_detached_helpers import running
from live_recovery_helpers import (
    AVD,
    owned_error_session,
    recover,
    request_file,
)


@pytest.fixture
def request_fixture(request):
    """Pass pytest cleanup registration into the fake SDK installer."""
    return request


def test_stopped_error_avd_restores_disk_state_then_releases_last(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    disk = seed_avd_state(
        state,
        AVD,
        packages=["com.example.validation"],
        settings={
            "system": {"accelerometer_rotation": "0", "user_rotation": "3"},
            "global": {"airplane_mode_on": "1"},
        },
        snapshot_packages=["com.snapshot.stale"],
    )
    request = request_file(tmp_path, package="com.example.validation")

    result = recover(folder, request)

    assert result.returncode == 0, result.stdout + result.stderr
    reply = json.loads(result.stdout)
    assert reply["reason"] == "owned_resources_cleaned"
    assert reply["restoration_complete"] is True
    assert reply["released"] is True
    assert reservations.held_avd(AVD) is None
    assert not list((state / "running").glob("emulator-*"))
    assert json.loads((disk / "packages.json").read_text(encoding="utf-8")) == []
    settings = json.loads((disk / "settings.json").read_text(encoding="utf-8"))
    assert settings == {
        "system": {"accelerometer_rotation": "1", "user_rotation": "0"},
        "global": {"airplane_mode_on": "0"},
    }
    calls = (state / "calls.log").read_text(encoding="utf-8")
    assert f"start {AVD} emulator-" in calls
    assert "-no-snapshot-load" in calls
    assert "-port" in calls
    assert "shell cmd package list packages --user 0 com.example.validation" in calls
    assert "shell sync" in calls
    assert "kill emulator-" in calls


def test_partial_restoration_retries_the_same_request_and_repeated_call_is_safe(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    disk = seed_avd_state(
        state,
        AVD,
        packages=["com.example.validation"],
        settings={
            "system": {"accelerometer_rotation": "0", "user_rotation": "3"},
            "global": {"airplane_mode_on": "1"},
        },
    )
    request_path = request_file(tmp_path, package="com.example.validation")
    (state / "fail-once").mkdir()
    (state / "fail-once" / "connectivity").touch()
    monkeypatch.setenv("FAKE_ANDROID_FAIL_COMMAND", "connectivity")

    failed = recover(folder, request_path)

    assert failed.returncode == 1, failed.stdout + failed.stderr
    partial = json.loads(failed.stdout)
    assert partial["reason"] == "restoration_failed"
    assert partial["restoration"] == {
        "uninstall_package": "done",
        "rotation": "done",
        "network_enabled": "pending",
    }
    assert reservations.held_avd(AVD) is not None
    monkeypatch.delenv("FAKE_ANDROID_FAIL_COMMAND")

    recovered = recover(folder, request_path)

    assert recovered.returncode == 0, recovered.stdout + recovered.stderr
    assert reservations.held_avd(AVD) is None
    assert json.loads((disk / "packages.json").read_text(encoding="utf-8")) == []
    repeated = recover(folder, request_path)
    assert repeated.returncode == 0
    assert json.loads(repeated.stdout)["reason"] == "already_recovered"


def test_replacement_generation_is_refused_without_device_commands(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    reservation_path = reservations.reservation_path(AVD)
    replacement = json.loads(reservation_path.read_text(encoding="utf-8"))
    replacement["generation"] = "replacement-generation"
    reservation_path.write_text(json.dumps(replacement), encoding="utf-8")
    request_path = request_file(tmp_path)

    result = recover(folder, request_path)

    assert result.returncode == 4
    assert json.loads(result.stdout)["reason"] == "stale_generation"
    assert not (state / "calls.log").exists()


def test_all_null_request_releases_without_cold_boot_or_device_commands(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    request_path = request_file(tmp_path, all_null=True)

    result = recover(folder, request_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["reason"] == "owned_resources_cleaned"
    assert reservations.held_avd(AVD) is None
    assert not running(state)
    assert "start " not in (state / "calls.log").read_text(encoding="utf-8")
