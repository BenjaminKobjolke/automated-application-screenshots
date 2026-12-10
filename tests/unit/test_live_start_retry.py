"""Unit coverage for retrying a live Flutter start that exits before app.started."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from screenshot_tool.flutter_daemon import FlutterDaemon
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_session_workflows import start_flutter_app
from screenshot_tool.live_types import LiveError

_EXITED = "Flutter exited before reporting app.started"
_TIMEOUT = "Flutter did not report app.started before timeout"


def _settings(tmp_path: Path) -> LiveSettings:
    return LiveSettings(target=LiveTarget.WINDOWS, port=8766, project_dir=tmp_path, start_timeout=10)


def _daemon(started: list[bool] | bool, running: bool) -> MagicMock:
    daemon = MagicMock(spec=FlutterDaemon)
    if isinstance(started, list):
        daemon.wait_for_started.side_effect = started
    else:
        daemon.wait_for_started.return_value = started
    daemon.is_running.return_value = running
    type(daemon).output = PropertyMock(side_effect=["first log", "second log"])
    return daemon


def test_early_exit_then_success_retries_once(tmp_path: Path):
    daemon = _daemon([False, True], running=False)

    start_flutter_app(daemon, _settings(tmp_path), "windows")

    assert [call.args for call in daemon.start.call_args_list] == [("windows",), ("windows",)]
    daemon.stop.assert_called_once()
    retry_timeout = daemon.wait_for_started.call_args_list[1].args[0]
    assert 0 < retry_timeout <= 10


def test_early_exit_twice_reports_exit_with_both_outputs(tmp_path: Path):
    daemon = _daemon(False, running=False)

    with pytest.raises(LiveError) as raised:
        start_flutter_app(daemon, _settings(tmp_path), "windows")

    assert raised.value.message == _EXITED
    assert "first log" in raised.value.output
    assert "second log" in raised.value.output
    assert daemon.start.call_count == 2


def test_real_timeout_is_not_retried(tmp_path: Path):
    daemon = _daemon(False, running=True)

    with pytest.raises(LiveError, match=_TIMEOUT):
        start_flutter_app(daemon, _settings(tmp_path), "windows")

    daemon.start.assert_called_once()
    daemon.stop.assert_not_called()


def test_exit_without_budget_left_is_not_retried(tmp_path: Path):
    daemon = _daemon(False, running=False)
    clock = iter([100.0, 100.0, 200.0])

    with patch("screenshot_tool.live_session_workflows.time.monotonic", side_effect=lambda: next(clock)):
        with pytest.raises(LiveError) as raised:
            start_flutter_app(daemon, _settings(tmp_path), "windows")

    assert raised.value.message == _EXITED
    daemon.start.assert_called_once()
    daemon.stop.assert_not_called()
