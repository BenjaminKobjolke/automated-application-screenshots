"""Tests for timeout handling in the live command interface."""

from unittest.mock import MagicMock

from live_cli_helpers import make_cli, responses

from screenshot_tool.live_session import LiveSession
from screenshot_tool.live_types import LiveEventTimeout


def test_stalled_app_link_returns_existing_timeout_error_without_waiting(monkeypatch):
    from screenshot_tool import live_cli

    session = MagicMock(spec=LiveSession)
    session.start.return_value = "windows"
    session.screens.side_effect = LiveEventTimeout("timed out waiting for app event 'screens'")
    clock = iter((100.0, 100.0, 200.0, 260.0))
    monkeypatch.setattr(live_cli, "_now", lambda: "10:00:00")
    monkeypatch.setattr(live_cli, "monotonic", lambda: next(clock))
    cli, output = make_cli(['{"command":"start"}', '{"command":"screens","id":8}'], session)

    cli.run()

    assert responses(output)[1] == {
        "ok": False,
        "error": "timed out waiting for app event 'screens'",
        "command": "screens",
        "id": 8,
    }
