"""Tests for restoring a locked or backgrounded Android app before a named shot."""

from unittest.mock import MagicMock

import pytest

from screenshot_tool.android_device_lock import DeviceLockState
from screenshot_tool.demo_protocol import DemoEvent
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_session import LiveError, ShotRequest
from screenshot_tool.live_session_android_recovery import capture_named_android_shot
from screenshot_tool.live_session_android_recovery import RecoveryObservations, _recovery_error, _restore_tracked_app
from screenshot_tool.live_system_window import SystemWindow
from tests.unit.live_session_helpers import make_session


def test_named_android_shot_waits_for_delayed_foreground_resume(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(True, False)
    screen.foreground_package.side_effect = [
        "com.example.other",
        "com.example.other",
        "com.example.app",
    ]
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = [
        DemoEvent(event="navigated", demo=None, name="home", hwnd=None),
        DemoEvent(event="screenshot", demo=None, name="home", hwnd=None, png=b"resumed"),
    ]

    assert session.shot(ShotRequest("home", tmp_path / "home.png")) == tmp_path / "home.png"

    assert screen.launch_app.call_args.args == ("com.example.app",)
    assert screen.foreground_package.call_count == 3
    assert (tmp_path / "home.png").read_bytes() == b"resumed"


def test_preflight_restore_allows_one_connector_retry_without_second_launch(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.side_effect = [
        DeviceLockState(False, True),
        DeviceLockState(True, False),
    ]
    screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = [
        DemoEvent(event="navigated", demo=None, name="home", hwnd=None),
        LiveError("app is in the background (lifecycle: paused)"),
        DemoEvent(event="screenshot", demo=None, name="home", hwnd=None, png=b"retry"),
    ]

    assert session.shot(ShotRequest("home", tmp_path / "home.png")) == tmp_path / "home.png"

    screen.wake_and_dismiss.assert_called_once()
    assert screen.launch_app.call_args.args == ("com.example.app",)
    assert session.app_link.request.call_count == 3
    assert (tmp_path / "home.png").read_bytes() == b"retry"


def test_named_shot_restore_passes_short_caller_deadline_to_device_commands(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.side_effect = [
        DeviceLockState(False, True),
        DeviceLockState(True, False),
    ]
    screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    output = tmp_path / "home.png"

    result = capture_named_android_shot(
        session,
        ShotRequest("home", output),
        4.0,
        lambda _app_link, _request, _timeout, _completed: output,
    )

    assert result == output
    assert screen.wake_and_dismiss.call_args.kwargs["timeout"] <= 4.0
    assert screen.launch_app.call_args.kwargs["timeout"] <= 4.0
    assert all(
        call.kwargs["timeout"] <= 4.0 for call in screen.device_lock_state.call_args_list
    )
    assert all(
        call.kwargs["timeout"] <= 4.0 for call in screen.foreground_package.call_args_list
    )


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


@pytest.mark.parametrize("failed_observation", ["lock", "foreground"])
def test_inactive_capture_still_attempts_restore_when_initial_observation_fails(tmp_path, failed_observation):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(None, None, "unavailable")
    screen.foreground_package.return_value = "com.example.other"
    if failed_observation == "lock":
        screen.device_lock_state.side_effect = [RuntimeError("lock query failed"), DeviceLockState(False, False)]
    else:
        screen.foreground_package.side_effect = [RuntimeError("foreground query failed"), "com.example.app"]
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = [
        LiveError("app is in the background (lifecycle: inactive)"),
        LiveError("app is in the background (lifecycle: inactive)"),
    ]

    with pytest.raises(LiveError):
        session.shot(ShotRequest("home", tmp_path / "home.png"))

    screen.wake_and_dismiss.assert_called_once()
    screen.launch_app.assert_called_once()
    assert screen.launch_app.call_args.args == ("com.example.app",)
    assert 0 < screen.launch_app.call_args.kwargs["timeout"] <= 30.0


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


def test_named_shot_waits_for_real_capture_after_several_inactive_responses(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(True, False)
    screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = [
        DemoEvent(event="navigated", demo=None, name="home", hwnd=None),
        LiveError("app lifecycle: inactive"), LiveError("app lifecycle: paused"),
        LiveError("app lifecycle: inactive"),
        DemoEvent(event="screenshot", demo=None, name="home", hwnd=None, png=b"real-image"),
    ]

    result = session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert result.read_bytes() == b"real-image"
    assert session.app_link.request.call_count == 5
    screen.wake_and_dismiss.assert_called_once()


def test_unreadable_lock_during_inactive_restore_can_still_capture_connector_image(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.side_effect = RuntimeError("policy unavailable")
    screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = [
        LiveError("app lifecycle: inactive"),
        DemoEvent(event="navigated", demo=None, name="home", hwnd=None),
        DemoEvent(event="screenshot", demo=None, name="home", hwnd=None, png=b"resumed"),
    ]

    result = session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert result.read_bytes() == b"resumed"
    screen.wake_and_dismiss.assert_called_once()


def test_capture_does_not_start_connector_request_after_device_commands_use_deadline(tmp_path, monkeypatch):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    now = [0.0]
    monkeypatch.setattr("screenshot_tool.live_session_android_recovery.time.monotonic", lambda: now[0])
    screen.device_lock_state.return_value = DeviceLockState(False, True)
    screen.wake_and_dismiss.side_effect = lambda **_kwargs: now.__setitem__(0, 5.0)
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")

    with pytest.raises(LiveError, match="deadline"):
        capture_named_android_shot(
            session,
            ShotRequest("home", tmp_path / "home.png"),
            4.0,
            lambda *_args: pytest.fail("connector request started after deadline"),
        )

    session.app_link.request.assert_not_called()
    assert not (tmp_path / "home.png").exists()


def test_healthy_android_capture_keeps_full_caller_timeout(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(True, False)
    screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    received = []

    result = capture_named_android_shot(
        session,
        ShotRequest("home", tmp_path / "home.png"),
        60.0,
        lambda _link, _request, timeout, _completed: received.append(timeout) or tmp_path / "home.png",
    )

    assert result == tmp_path / "home.png"
    assert received[0] > 59.0


def _use_fake_recovery_clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("screenshot_tool.live_session_android_recovery.time.monotonic", lambda: now[0])
    monkeypatch.setattr(
        "screenshot_tool.live_session_android_recovery.time.sleep",
        lambda seconds: now.__setitem__(0, now[0] + seconds),
    )
