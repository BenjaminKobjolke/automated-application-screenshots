"""Tests for Android live-session startup, port reversal and package tracking."""

from unittest.mock import MagicMock

from screenshot_tool.android_device_lock import DeviceLockState
from screenshot_tool.app_logger import AppLogger
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_config import LiveTarget
from screenshot_tool.live_system_window import SystemWindow
from tests.unit.live_session_helpers import make_session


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
