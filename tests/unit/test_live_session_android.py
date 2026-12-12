"""Tests for live-session recovery and Android startup behavior."""

from unittest.mock import MagicMock

import pytest

from screenshot_tool.app_logger import AppLogger
from screenshot_tool.android_device_lock import DeviceLockState
from screenshot_tool.demo_protocol import DemoEvent
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_config import LiveTarget
from screenshot_tool.live_session import LiveError, ShotRequest
from screenshot_tool.live_session_android_recovery import capture_named_android_shot
from screenshot_tool.live_system_window import SystemWindow
from screenshot_tool.live_types import (
    LiveConnectionLost,
    LiveFlutterExited,
    ReloadOutcome,
    ReloadResult,
)
from tests.unit.live_session_helpers import make_session


@pytest.mark.parametrize("failure", [LiveConnectionLost("lost"), LiveFlutterExited("exited")])
def test_named_android_shot_recovers_once_after_lost_connection(tmp_path, failure):
    session, emulator = make_session(tmp_path)
    session.app_link.request.side_effect = [
        failure,
        DemoEvent(event="navigated", demo=None, name="home", hwnd=None),
        DemoEvent(event="screenshot", demo=None, name="home", hwnd=None, png=b"recovered"),
    ]
    emulator.device_state.return_value = "emulator-5554 is still listed"
    emulator.ensure.return_value = "emulator-5556"
    session._relaunch = MagicMock(return_value=ReloadResult(ReloadOutcome.RELAUNCHED))

    assert session.shot(ShotRequest("home", tmp_path / "home.png")) == tmp_path / "home.png"

    emulator.ensure.assert_called_once_with(
        None, False, float(session.settings.start_timeout), session.settings.gpu
    )
    assert session._device == "emulator-5556"
    session._relaunch.assert_called_once()
    assert session.app_link.request.call_count == 3
    assert (tmp_path / "home.png").read_bytes() == b"recovered"


def test_lost_connection_relaunch_uses_guarded_named_capture(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(True, False)
    screen.foreground_package.side_effect = ["com.example.app", "com.example.other", "com.example.app"]
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = [
        LiveConnectionLost("lost"),
        DemoEvent(event="navigated", demo=None, name="home", hwnd=None),
        DemoEvent(event="screenshot", demo=None, name="home", hwnd=None, png=b"recovered"),
    ]
    emulator.device_state.return_value = "emulator-5554 is still listed"
    emulator.ensure.return_value = "emulator-5556"
    session._relaunch = MagicMock(return_value=ReloadResult(ReloadOutcome.RELAUNCHED))

    assert session.shot(ShotRequest("home", tmp_path / "home.png")) == tmp_path / "home.png"

    assert screen.launch_app.call_args.args == ("com.example.app",)
    assert (tmp_path / "home.png").read_bytes() == b"recovered"


def test_named_android_shot_reports_device_state_when_recovery_fails(tmp_path):
    session, emulator = make_session(tmp_path)
    session.app_link.request.side_effect = [
        LiveConnectionLost("initial disconnect"),
        LiveConnectionLost("retry disconnect"),
    ]
    emulator.device_state.return_value = "emulator-5554 is not listed by adb"
    session._relaunch = MagicMock(return_value=ReloadResult(ReloadOutcome.RELAUNCHED))

    with pytest.raises(LiveError, match="emulator-5554 is not listed by adb"):
        session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert session.app_link.request.call_count == 2


def test_named_android_shot_restores_tracked_package_after_focus_loss(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.foreground_package.side_effect = ["com.example.other", "com.example.app"]
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = [
        DemoEvent(event="navigated", demo=None, name="home", hwnd=None),
        DemoEvent(event="screenshot", demo=None, name="home", hwnd=None, png=b"recovered"),
    ]

    assert session.shot(ShotRequest("home", tmp_path / "home.png")) == tmp_path / "home.png"

    assert screen.launch_app.call_args.args == ("com.example.app",)
    assert screen.foreground_package.call_count == 2
    assert session.app_link.request.call_count == 2
    assert (tmp_path / "home.png").read_bytes() == b"recovered"


def test_named_android_shot_recovers_from_inactive_app_error(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = [
        LiveError("app is in the background (lifecycle: inactive)"),
        DemoEvent(event="navigated", demo=None, name="home", hwnd=None),
        DemoEvent(event="screenshot", demo=None, name="home", hwnd=None, png=b"recovered"),
    ]

    assert session.shot(ShotRequest("home", tmp_path / "home.png")) == tmp_path / "home.png"

    assert screen.launch_app.call_args.args == ("com.example.app",)
    assert session.app_link.request.call_count == 3


def test_named_android_shot_reports_foreground_and_lifecycle_when_restore_fails(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.foreground_package.side_effect = [
        "com.example.app",
        "com.example.other",
        "com.example.other",
    ]
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = LiveError(
        "app is in the background (lifecycle: inactive)"
    )

    with pytest.raises(LiveError) as error:
        session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert "com.example.other" in error.value.message
    assert "connected package=com.example.app" in error.value.message
    assert "lifecycle: inactive" in error.value.message
    assert screen.launch_app.call_args.args == ("com.example.app",)
    screen.capture_png.assert_not_called()
    session.app_link.request.assert_called_once()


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
        DemoEvent(event="navigated", demo=None, name="home", hwnd=None),
        DemoEvent(event="screenshot", demo=None, name="home", hwnd=None, png=b"retry"),
    ]

    assert session.shot(ShotRequest("home", tmp_path / "home.png")) == tmp_path / "home.png"

    screen.wake_and_dismiss.assert_called_once()
    assert screen.launch_app.call_args.args == ("com.example.app",)
    assert session.app_link.request.call_count == 4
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
        lambda _app_link, _request, _timeout: output,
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
            lambda _app_link, _request, _timeout: tmp_path / "home.png",
        )

    assert "connected package=com.example.app" in error.value.message
    assert "foreground package=com.example.app" in error.value.message
    assert "keyguard showing or device asleep" in error.value.message


def test_named_android_shot_reports_unreadable_lock_without_claiming_keyguard(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    unreadable = DeviceLockState(None, None, "permission denied")
    screen.device_lock_state.return_value = unreadable
    screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = screen
    session._system_window = SystemWindow(screen, "com.example.app")
    session.app_link.request.side_effect = [
        LiveError("app is in the background (lifecycle: paused)"),
        LiveError("app is in the background (lifecycle: paused)"),
    ]

    with pytest.raises(LiveError) as error:
        session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert "lock state unreadable" in error.value.message
    assert "permission denied" in error.value.message
    assert "keyguard showing" not in error.value.message
    assert "connected package=com.example.app" in error.value.message
    assert not (tmp_path / "home.png").exists()
    screen.capture_png.assert_not_called()


def test_named_android_shot_keeps_package_unknown_when_identity_was_not_recorded(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(False, True)
    screen.foreground_package.return_value = None
    emulator.device_screen.return_value = screen
    session.app_link.request.side_effect = [
        LiveError("app is in the background (lifecycle: paused)"),
        LiveError("app is in the background (lifecycle: paused)"),
    ]

    with pytest.raises(LiveError) as error:
        session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert "connected package=unknown" in error.value.message
    assert "lock state unreadable" not in error.value.message
    assert "unlock the emulator and retry" in error.value.message
    screen.launch_app.assert_not_called()
    assert not (tmp_path / "home.png").exists()


def test_missing_package_keeps_app_only_behavior_after_inactive_capture(tmp_path):
    session, emulator = make_session(tmp_path)
    screen = MagicMock(spec=DeviceScreen)
    screen.device_lock_state.return_value = DeviceLockState(True, False)
    screen.foreground_package.return_value = None
    emulator.device_screen.return_value = screen
    session.app_link.request.side_effect = [
        LiveError("app is in the background (lifecycle: paused)"),
        LiveError("app is in the background (lifecycle: paused)"),
    ]

    with pytest.raises(LiveError) as error:
        session.shot(ShotRequest("home", tmp_path / "home.png"))

    assert "connected package=unknown" in error.value.message
    assert "device awake and keyguard clear" in error.value.message
    assert "unlock the emulator and retry" not in error.value.message
    screen.launch_app.assert_not_called()
    assert session.app_link.request.call_count == 2
    assert not (tmp_path / "home.png").exists()


@pytest.mark.parametrize(
    ("target", "screen"),
    [(LiveTarget.ANDROID_EMULATOR, None), (LiveTarget.WINDOWS, "home")],
)
def test_shot_does_not_recover_without_named_android_screen(tmp_path, target, screen):
    session, emulator = make_session(tmp_path, target)
    session.app_link.request.side_effect = LiveConnectionLost("disconnected")

    with pytest.raises(LiveConnectionLost):
        session.shot(ShotRequest(screen, tmp_path / "shot.png"))

    emulator.ensure.assert_not_called()


def test_android_start_tracks_app_package_after_connection(tmp_path):
    session, emulator = make_session(tmp_path)
    emulator.ensure.return_value = "emulator-5554"
    device_screen = MagicMock(spec=DeviceScreen)
    device_screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = device_screen
    session._started = False
    session.daemon.wait_for_started.return_value = True

    session.start()

    emulator.device_screen.assert_called_once_with()
    device_screen.foreground_package.assert_called_once_with()
    assert isinstance(session._system_window, SystemWindow)
    assert session._system_window._app_package == "com.example.app"


def test_android_start_refreshes_lock_after_flutter_before_reset_and_tracking(tmp_path):
    session, emulator = make_session(tmp_path)
    emulator.ensure.return_value = "emulator-5554"
    session._started = False
    session.daemon.wait_for_started.return_value = True
    session._track_app_package = MagicMock(wraps=session._track_app_package)
    calls = MagicMock()
    calls.attach_mock(session.daemon.start, "flutter_start")
    calls.attach_mock(emulator.wake_and_dismiss, "wake")
    calls.attach_mock(session.app_link.accept_and_reset, "reset")
    calls.attach_mock(session._track_app_package, "track")

    session.start()

    names = [call[0] for call in calls.mock_calls]
    assert names.index("flutter_start") < names.index("wake")
    assert names.index("wake") < names.index("reset") < names.index("track")


def test_android_start_reverses_automation_port_before_flutter_starts(tmp_path):
    session, emulator = make_session(tmp_path)
    emulator.ensure.return_value = "emulator-5554"
    session._started = False
    session.daemon.wait_for_started.return_value = True
    calls = MagicMock()
    calls.attach_mock(emulator.reverse_port, "reverse_port")
    calls.attach_mock(session.daemon.start, "daemon_start")

    session.start()

    assert calls.mock_calls.index(("reverse_port", (8766,), {})) < calls.mock_calls.index(
        ("daemon_start", ("emulator-5554",), {})
    )


def test_windows_start_does_not_reverse_port(tmp_path):
    session, emulator = make_session(tmp_path, LiveTarget.WINDOWS)
    session._started = False
    session.daemon.wait_for_started.return_value = True

    session.start()

    emulator.reverse_port.assert_not_called()


def test_relaunch_reapplies_port_reverse(tmp_path):
    session, emulator = make_session(tmp_path)
    session._device = "emulator-5554"
    session.daemon.wait_for_started.return_value = True
    calls = MagicMock()
    calls.attach_mock(emulator.reverse_port, "reverse_port")
    calls.attach_mock(session.daemon.start, "daemon_start")
    calls.attach_mock(emulator.wake_and_dismiss, "wake")
    calls.attach_mock(session.app_link.accept_and_reset, "reset")

    session._relaunch("")

    assert calls.mock_calls.index(("reverse_port", (8766,), {})) < calls.mock_calls.index(
        ("daemon_start", ("emulator-5554",), {})
    )
    assert calls.mock_calls.index(("daemon_start", ("emulator-5554",), {})) < calls.mock_calls.index(
        ("wake", (), {})
    ) < calls.mock_calls.index(
        ("reset", (session.settings, float(session.settings.start_timeout)), {})
    )


def test_android_start_does_not_track_package_behind_persistent_keyguard(tmp_path):
    session, emulator = make_session(tmp_path)
    emulator.ensure.return_value = "emulator-5554"
    device_screen = MagicMock(spec=DeviceScreen)
    device_screen.device_lock_state.return_value = DeviceLockState(True, True)
    device_screen.foreground_package.return_value = "com.example.app"
    emulator.device_screen.return_value = device_screen
    session._started = False
    session.daemon.wait_for_started.return_value = True

    session.start()

    assert session._system_window is None


def test_android_start_keeps_app_routing_when_package_cannot_be_read(tmp_path, monkeypatch):
    session, emulator = make_session(tmp_path)
    emulator.ensure.return_value = "emulator-5554"
    device_screen = MagicMock(spec=DeviceScreen)
    device_screen.foreground_package.side_effect = OSError("adb unavailable")
    emulator.device_screen.return_value = device_screen
    session._started = False
    session.daemon.wait_for_started.return_value = True
    warning = MagicMock()
    monkeypatch.setattr(AppLogger, "warning", warning)

    session.start()

    assert session._system_window is None
    assert warning.called
