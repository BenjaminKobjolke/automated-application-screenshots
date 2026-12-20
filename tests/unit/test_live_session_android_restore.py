"""Tests for restoring a locked or backgrounded Android app before a named shot."""

from unittest.mock import MagicMock

import pytest

from screenshot_tool.android_device_lock import DeviceLockState
from screenshot_tool.demo_protocol import DemoEvent
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_session import LiveError, ShotRequest
from screenshot_tool.live_session_android_recovery import capture_named_android_shot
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
