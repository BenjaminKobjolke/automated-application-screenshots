"""Deadline behavior for Android named screenshot recovery."""

from unittest.mock import MagicMock

import pytest

from screenshot_tool.android_device_lock import DeviceLockState
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_session import LiveError, ShotRequest
from screenshot_tool.live_session_android_recovery import capture_named_android_shot
from screenshot_tool.live_system_window import SystemWindow
from tests.unit.live_session_helpers import make_session


def test_capture_does_not_start_connector_request_after_device_commands_use_deadline(
    tmp_path, monkeypatch
):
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
