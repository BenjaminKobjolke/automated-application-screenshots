"""Diagnostics for Android named screenshot recovery failures."""

from unittest.mock import MagicMock

import pytest

from screenshot_tool.android_device_lock import DeviceLockState
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_session import LiveError, ShotRequest
from screenshot_tool.live_session_android_recovery import (
    RecoveryObservations,
    _recovery_error,
    _restore_tracked_app,
    capture_named_android_shot,
)
from screenshot_tool.live_system_window import SystemWindow
from tests.unit.live_session_helpers import make_session


def test_named_shot_wake_failure_keeps_tracked_package_and_lock_diagnostics(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(False, True)
    screen.foreground_package.return_value = "com.example.app"
    screen.wake_and_dismiss.side_effect = LiveError("Android wake command timed out")
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")

    with pytest.raises(LiveError) as error:
        capture_named_android_shot(
            session,
            ShotRequest("home", tmp_path / "home.png"),
            4.0,
            lambda _app_link, _request, _timeout, _completed: tmp_path / "home.png",
        )

    assert "connected package=com.example.app" in error.value.message
    assert "foreground package=com.example.app" in error.value.message
    assert "keyguard showing or device asleep" in error.value.message


def test_named_android_shot_reports_unreadable_lock_without_claiming_keyguard(tmp_path, monkeypatch):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    unreadable = DeviceLockState(None, None, "permission denied")
    screen.device_lock_state.return_value = unreadable
    screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = LiveError("app is in the background (lifecycle: paused)")
    _use_fake_recovery_clock(monkeypatch)

    with pytest.raises(LiveError) as error:
        session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert "lock state unreadable" in error.value.message
    assert "permission denied" in error.value.message
    assert "phase=connector capture" in error.value.message
    assert "capture attempts=" in error.value.message
    assert "elapsed=" in error.value.message
    assert "keyguard showing" not in error.value.message
    assert "connected package=com.example.app" in error.value.message
    assert not (tmp_path / "home.png").exists()
    screen.capture_png.assert_not_called()


def test_named_android_shot_keeps_package_unknown_when_identity_was_not_recorded(tmp_path, monkeypatch):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(True, False)
    screen.foreground_package.return_value = None
    emulator.device_screen.return_value = screen
    session.app_link.request.side_effect = LiveError("app is in the background (lifecycle: paused)")
    _use_fake_recovery_clock(monkeypatch)

    with pytest.raises(LiveError) as error:
        session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert "connected package=unknown" in error.value.message
    assert "lock state unreadable" not in error.value.message
    assert "relaunch the app and retry the named capture" in error.value.message
    screen.launch_app.assert_not_called()
    assert not (tmp_path / "home.png").exists()


def test_missing_package_keeps_app_only_behavior_after_inactive_capture(tmp_path, monkeypatch):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(True, False)
    screen.foreground_package.return_value = None
    emulator.device_screen.return_value = screen
    session.app_link.request.side_effect = LiveError("app is in the background (lifecycle: paused)")
    _use_fake_recovery_clock(monkeypatch)

    with pytest.raises(LiveError) as error:
        session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert "connected package=unknown" in error.value.message
    assert "device awake and keyguard clear" in error.value.message
    assert "unlock the emulator and retry" not in error.value.message
    screen.launch_app.assert_not_called()
    assert session.app_link.request.call_count > 2
    assert not (tmp_path / "home.png").exists()


@pytest.mark.parametrize("deadline_expired", [False, True])
@pytest.mark.parametrize("observations", [
    RecoveryObservations("com.example.app", "com.example.app", DeviceLockState(True, True)),
    RecoveryObservations(None, None, DeviceLockState(False, False)),
    RecoveryObservations("com.example.app", None, None, errors=("x" * 1000,)),
])
def test_recovery_error_uses_collected_observations_without_device_queries(
    tmp_path, monkeypatch, deadline_expired, observations
):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    if deadline_expired:
        monkeypatch.setattr("screenshot_tool.live_session_android_recovery.time.monotonic", lambda: 10_000)

    error = _recovery_error(session, "lifecycle inactive", "still inactive", observations)

    screen.device_lock_state.assert_not_called()
    screen.foreground_package.assert_not_called()
    if observations.lock_state and observations.lock_state.locked is True:
        assert "unlock the emulator and retry" in error.message
    elif observations.lock_state is None:
        assert "lock state unreadable" in error.message
    if observations.package is None and session._system_window is None:
        assert "connected package=unknown" in error.message
    assert len(error.message) < 800


def test_restore_observations_include_selected_device_and_bound_error_text(tmp_path):
    session, emulator = make_session(tmp_path)
    emulator.serial = "emulator-5562"
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(False, True)
    screen.foreground_package.return_value = "com.example.other"
    screen.wake_and_dismiss.side_effect = RuntimeError("x" * 1000)
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")

    with pytest.raises(LiveError) as error:
        _restore_tracked_app(session, "lifecycle inactive", 1.0)

    assert "device=emulator-5562" in error.value.message
    assert len(error.value.message) < 800


def _use_fake_recovery_clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("screenshot_tool.live_session_android_recovery.time.monotonic", lambda: now[0])
    monkeypatch.setattr(
        "screenshot_tool.live_session_android_recovery.time.sleep",
        lambda seconds: now.__setitem__(0, now[0] + seconds),
    )
