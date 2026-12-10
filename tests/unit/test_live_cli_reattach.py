"""Tests for the reattach live command."""

from unittest.mock import MagicMock

from live_cli_helpers import make_cli, responses

from screenshot_tool.live_session import LiveError, LiveSession, ReattachOutcome


def test_reattach_reports_outcome_and_echoes_id():
    session = MagicMock(spec=LiveSession)
    session.start.return_value = "emulator-5554"
    session.reattach.return_value = ReattachOutcome.RELAUNCHED
    cli, output = make_cli(['{"command":"start"}', '{"command":"reattach","id":4}'], session)

    cli.run()

    assert responses(output)[1] == {
        "ok": True,
        "command": "reattach",
        "result": "relaunched",
        "id": 4,
    }


def test_reattach_live_error_becomes_failure_reply():
    session = MagicMock(spec=LiveSession)
    session.start.return_value = "emulator-5554"
    session.reattach.side_effect = LiveError(
        "Flutter did not report app.started before timeout", "build log"
    )
    cli, output = make_cli(['{"command":"start"}', '{"command":"reattach"}'], session)

    cli.run()

    assert responses(output)[1] == {
        "ok": False,
        "error": "Flutter did not report app.started before timeout",
        "output": "build log",
        "command": "reattach",
    }


def test_reattach_before_start_returns_not_started():
    session = MagicMock(spec=LiveSession)
    cli, output = make_cli(['{"command":"reattach"}'], session)

    cli.run()

    assert responses(output)[0] == {"ok": False, "error": "not started", "command": "reattach"}
    session.reattach.assert_not_called()
