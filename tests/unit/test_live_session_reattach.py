"""Tests for reattaching a live session after the app process was killed."""

from pathlib import Path

import pytest
from live_session_helpers import make_session

from screenshot_tool.live_types import (
    LiveConnectionLost,
    LiveError,
    LiveEventTimeout,
    LiveFlutterExited,
    ReattachOutcome,
)


def test_reattach_alive_app_is_a_noop(tmp_path: Path):
    session, _emulator = make_session(tmp_path)
    session.daemon.is_running.return_value = True

    assert session.reattach() is ReattachOutcome.CONNECTED
    session.app_link.request.assert_called_once_with({"command": "list_screens"}, "screens", 10.0)
    session.daemon.stop.assert_not_called()
    session.daemon.start.assert_not_called()


def test_reattach_relaunches_after_flutter_exit(tmp_path: Path):
    session, emulator = make_session(tmp_path)
    session._device = "emulator-5554"
    session.daemon.is_running.return_value = False
    session.daemon.wait_for_started.return_value = True

    assert session.reattach() is ReattachOutcome.RELAUNCHED
    session.app_link.request.assert_not_called()
    emulator.reverse_port.assert_called_once_with(8766)
    session.daemon.start.assert_called_once_with("emulator-5554")
    session.daemon.wait_for_started.assert_called_once()
    session.app_link.accept_and_reset.assert_called_once()
    emulator.ensure.assert_not_called()


@pytest.mark.parametrize("error_type", [LiveConnectionLost, LiveFlutterExited, LiveEventTimeout])
def test_reattach_relaunches_when_probe_finds_closed_connection(tmp_path: Path, error_type):
    session, _emulator = make_session(tmp_path)
    session._device = "emulator-5554"
    session.daemon.is_running.side_effect = [True, False]
    session.daemon.wait_for_started.return_value = True
    session.app_link.request.side_effect = error_type("app connection closed")

    assert session.reattach() is ReattachOutcome.RELAUNCHED
    session.daemon.stop.assert_called_once()
    session.daemon.start.assert_called_once_with("emulator-5554")


def test_reattach_failed_relaunch_raises_live_error(tmp_path: Path):
    session, _emulator = make_session(tmp_path)
    session._device = "emulator-5554"
    session.daemon.is_running.return_value = False
    session.daemon.wait_for_started.return_value = False

    with pytest.raises(LiveError, match="app.started"):
        session.reattach()


def test_reattach_requires_started_session(tmp_path: Path):
    session, _emulator = make_session(tmp_path)
    session._started = False

    with pytest.raises(LiveError, match="live session is not started"):
        session.reattach()


def test_reattach_app_error_event_is_not_swallowed(tmp_path: Path):
    session, _emulator = make_session(tmp_path)
    session.daemon.is_running.return_value = True
    session.app_link.request.side_effect = LiveError("app command failed")

    with pytest.raises(LiveError, match="app command failed"):
        session.reattach()
    session.daemon.stop.assert_not_called()
    session.daemon.start.assert_not_called()
