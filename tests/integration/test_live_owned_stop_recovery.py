"""Compatibility stop-owned CLI recovery scenarios backed only by the fake Android SDK."""

from __future__ import annotations

import json

import pytest
from android_fake_helpers import install_fake_android, seed_avd_state
from live_detached_helpers import running
from live_recovery_helpers import AVD, OWNER, owned_error_session, request_file, stop_owned

from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_ownership import OWNER_ENV, LiveOwner
from screenshot_tool.live_recovery_state import RecoveryBinding
from screenshot_tool.live_recovery_store import RecoveryStore
from screenshot_tool.live_recovery_types import ObligationStatus, RecoveryRequest


@pytest.fixture
def request_fixture(request):
    """Pass pytest cleanup registration into the fake SDK installer."""
    return request


def test_stop_owned_restores_error_reservation_and_repeated_call_returns_noop(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    seed_avd_state(
        state,
        AVD,
        packages=["com.example.validation"],
        settings={"system": {"accelerometer_rotation": "0", "user_rotation": "3"}},
    )
    request = request_file(tmp_path, package="com.example.validation")

    stopped = stop_owned(folder, request=request)

    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    reply = json.loads(stopped.stdout)
    assert reply == {
        "ok": True,
        "schema_version": 1,
        "action": "stopped",
        "reason": "owned_resources_cleaned",
    }
    assert reservations.held_avd(AVD) is None
    calls = (state / "calls.log").read_text(encoding="utf-8")
    assert "shell pm uninstall com.example.validation" in calls
    assert calls.count("shell cmd package list packages --user 0 com.example.validation") == 2
    assert calls.index("shell sync") < calls.index("kill emulator-")

    repeated = stop_owned(folder)
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert json.loads(repeated.stdout)["action"] == "noop"
    assert json.loads(repeated.stdout)["reason"] == "already_recovered"


@pytest.mark.parametrize(
    ("variable", "duration"),
    [("FAKE_ANDROID_KILL_OFFLINE_SECONDS", "1"), ("FAKE_ANDROID_KILL_UNREADABLE_SECONDS", "2")],
)
def test_stop_owned_waits_through_fake_shutdown_transition(
    tmp_path, monkeypatch, request_fixture, variable, duration
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    seed_avd_state(state, AVD, packages=["com.example.validation"])
    request = request_file(tmp_path, package="com.example.validation")
    monkeypatch.setenv(variable, duration)

    stopped = stop_owned(folder, request=request)

    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert json.loads(stopped.stdout)["reason"] == "owned_resources_cleaned"
    assert reservations.held_avd(AVD) is None
    calls = (state / "calls.log").read_text(encoding="utf-8")
    assert "kill emulator-" in calls
    assert not list((state / "running").glob("*"))


def test_flushed_retry_releases_without_a_second_emulator_launch(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    request_path = request_file(tmp_path, package="com.example.validation")
    request = RecoveryRequest.from_json(request_path.read_bytes())
    binding = RecoveryBinding(LiveOwner(OWNER), "recovery-generation-a", folder, request)
    recovery = RecoveryStore(folder)
    started = recovery.begin(binding).record
    assert started is not None
    progress = started.progress.model_copy(
        update={
            "uninstall_package": ObligationStatus.DONE,
            "rotation": ObligationStatus.DONE,
            "network_enabled": ObligationStatus.DONE,
        }
    )
    assert recovery.save_progress(binding, progress, restoration_flushed=True).record is not None

    result = stop_owned(folder)

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["reason"] == "owned_resources_cleaned"
    assert reservations.held_avd(AVD) is None
    calls = (state / "calls.log").read_text(encoding="utf-8")
    assert "start " not in calls


def test_stop_owned_accepts_explicit_all_null_request_without_booting(tmp_path, monkeypatch, request_fixture):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    request = request_file(tmp_path, all_null=True)

    result = stop_owned(folder, request=request)

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["action"] == "stopped"
    assert reservations.held_avd(AVD) is None
    assert not running(state)
    assert "start " not in (state / "calls.log").read_text(encoding="utf-8")


def test_stop_owned_bare_retry_reuses_saved_request_after_uncertain_restoration(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    seed_avd_state(state, AVD, packages=["com.example.validation"])
    request = request_file(tmp_path, package="com.example.validation")
    monkeypatch.setenv("FAKE_ANDROID_FAIL_COMMAND", "connectivity")
    failure_marker = state / "fail-once"
    failure_marker.mkdir()
    (failure_marker / "connectivity").touch()

    failed = stop_owned(folder, request=request)

    assert failed.returncode == 1, failed.stdout + failed.stderr
    assert json.loads(failed.stdout)["reason"] == "restoration_failed"
    held = reservations.held_avd(AVD)
    assert held is not None
    assert held.state.value == "error"
    assert held.ready is False
    assert held.recovery_digest is not None
    assert (folder / "live-recovery.json").is_file()

    monkeypatch.delenv("FAKE_ANDROID_FAIL_COMMAND")
    retried = stop_owned(folder)

    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert json.loads(retried.stdout)["action"] == "stopped"
    assert reservations.held_avd(AVD) is None


def test_stop_owned_requires_explicit_request_for_legacy_error_without_saved_evidence(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    reservation_path = reservations.reservation_path(AVD)
    before = reservation_path.read_bytes()

    result = stop_owned(folder)

    assert result.returncode == 1
    assert json.loads(result.stdout)["reason"] == "restoration_request_required"
    assert reservation_path.read_bytes() == before
    assert not (folder / "live-recovery.json").exists()
    assert not (state / "calls.log").exists()


def test_stop_owned_foreign_owner_and_stale_generation_leave_error_session_untouched(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    request = request_file(tmp_path, all_null=True)
    reservation_path = reservations.reservation_path(AVD)
    owner_path = folder / "live-owner.json"
    before = reservation_path.read_bytes(), owner_path.read_bytes()

    monkeypatch.setenv(OWNER_ENV, "foreign-owner")
    foreign = stop_owned(folder, request=request)
    assert foreign.returncode == 1
    assert (reservation_path.read_bytes(), owner_path.read_bytes()) == before
    assert not (state / "calls.log").exists()

    monkeypatch.setenv(OWNER_ENV, OWNER)
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_GENERATION", "stale-generation")
    stale = stop_owned(folder, request=request)
    assert stale.returncode == 1
    assert (reservation_path.read_bytes(), owner_path.read_bytes()) == before
    assert not (state / "calls.log").exists()


def test_stop_owned_request_does_not_authorize_an_ordinary_session(
    tmp_path, monkeypatch, request_fixture
):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    monkeypatch.setenv(OWNER_ENV, OWNER)
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_GENERATION", "recovery-generation-a")
    manual = tmp_path / "manual-session"
    SessionFile(12345, "manual-token", 987, 1.0).write(manual)
    session_file = manual / "live-session.json"
    before = session_file.read_bytes()
    request = request_file(tmp_path, all_null=True)

    result = stop_owned(manual, request=request)

    assert result.returncode == 1
    assert json.loads(result.stdout)["reason"] == "ownership_unverifiable"
    assert session_file.read_bytes() == before
    assert not (state / "calls.log").exists()


def test_stop_owned_retries_an_interrupted_stopping_claim(tmp_path, monkeypatch, request_fixture):
    state = install_fake_android(tmp_path, monkeypatch, request_fixture)
    folder, reservations = owned_error_session(tmp_path, monkeypatch)
    request_path = request_file(tmp_path, package="com.example.validation")
    request = RecoveryRequest.from_json(request_path.read_bytes())
    binding = RecoveryBinding(LiveOwner(OWNER), "recovery-generation-a", folder, request)
    assert RecoveryStore(folder).begin(binding).record is not None
    assert reservations.claim_recovery(binding)

    result = stop_owned(folder)

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["action"] == "stopped"
    assert reservations.held_avd(AVD) is None
    assert "kill emulator-" in (state / "calls.log").read_text(encoding="utf-8")
