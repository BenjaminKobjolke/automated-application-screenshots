"""CLI replies and session behavior for the external attach mode."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from live_session_helpers import make_session

from screenshot_tool.demo_protocol import DemoEvent
from screenshot_tool.emulator_claim import RegistryGuard
from screenshot_tool.live_cli import LiveCLI
from screenshot_tool.live_external_types import (
    AppProcessIdentity,
    ExternalAttachment,
    ExternalAttachReason,
    ExternalAttachRefused,
    ExternalAttachRequest,
)
from screenshot_tool.live_session import LiveSession
from screenshot_tool.live_types import LiveConnectionLost, LiveError, ReattachOutcome, ShotRequest

_REQUEST = {"command": "reattach_external", "id": "request-42", "package": "com.example.app", "pid": 42}


@pytest.fixture
def cli() -> tuple[LiveCLI, Mock]:
    session = Mock(spec=LiveSession)
    session.device_state.return_value = None
    driver = LiveCLI(session)
    driver.respond('{"command":"start"}')
    return driver, session


def test_attach_reply_echoes_request_id(cli: tuple[LiveCLI, Mock]) -> None:
    driver, session = cli
    app = AppProcessIdentity("com.example.app", 42, 10234, 12345)
    attachment = ExternalAttachment("emulator-5554", "Fake_AVD", app)
    session.reattach_external.return_value = attachment
    reply = driver.respond(json.dumps(_REQUEST))
    assert reply.response == {**attachment.to_json(), "id": _REQUEST["id"]}
    assert reply.keep_going
    session.reattach_external.assert_called_once_with(ExternalAttachRequest(app.package, app.pid))


def test_attach_refusal_echoes_reason_without_extra_adb_reads(cli: tuple[LiveCLI, Mock]) -> None:
    driver, session = cli
    session.reattach_external.side_effect = ExternalAttachRefused(
        ExternalAttachReason.PROCESS_MISMATCH, "different PID"
    )
    reply = driver.respond(json.dumps(_REQUEST))
    assert reply.response == {
        "ok": False, "command": "reattach_external", "id": _REQUEST["id"],
        "reason": "process_mismatch", "error": "different PID",
    }
    session.device_state.assert_not_called()


def test_invalid_input_never_reaches_session(cli: tuple[LiveCLI, Mock]) -> None:
    driver, session = cli
    reply = driver.respond(json.dumps({**_REQUEST, "pid": True}))
    assert reply.response["ok"] is False
    assert reply.response["id"] == _REQUEST["id"]
    assert "pid" in str(reply.response["error"])
    session.reattach_external.assert_not_called()
    session.device_state.assert_not_called()


def test_attach_requires_start() -> None:
    session = Mock(spec=LiveSession)
    reply = LiveCLI(session).respond(json.dumps(_REQUEST))
    assert reply.response["error"] == "not started"
    assert reply.response["id"] == _REQUEST["id"]
    session.reattach_external.assert_not_called()


@pytest.mark.parametrize("screen", [None, "registered"])
@pytest.mark.parametrize("lost", [False, True])
def test_external_shot_does_not_restore_android(tmp_path: Path, screen: str | None, lost: bool) -> None:
    session, emulator = make_session(tmp_path)
    session._external = True
    session.app_link.request.return_value = DemoEvent(
        event="screenshot", demo=None, name=None, hwnd=None, png=b"captured"
    )
    request = ShotRequest(screen, tmp_path / "out.png")
    if lost:
        session.app_link.request.side_effect = LiveConnectionLost("closed")
        with pytest.raises(LiveConnectionLost, match="closed"):
            session.shot(request)
    else:
        assert session.shot(request).read_bytes() == b"captured"
    emulator.ensure.assert_not_called()
    emulator.wake_and_dismiss.assert_not_called()
    emulator.device_screen.assert_not_called()
    session.daemon.start.assert_not_called()


def test_refused_attach_keeps_recovery_disabled_until_ordinary_reattach(tmp_path: Path) -> None:
    session, emulator = make_session(tmp_path)
    session._device = "emulator-5554"
    emulator.serial = session._device
    emulator.claim = Mock(spec=RegistryGuard)
    emulator.app_process.return_value.identity.return_value = None
    session.daemon.is_running.return_value = False
    session.daemon.wait_for_started.return_value = True

    with pytest.raises(ExternalAttachRefused):
        session.reattach_external(ExternalAttachRequest("com.example.app", 42))
    with pytest.raises(LiveError, match="reattach"):
        session.reload()
    session.daemon.restart.assert_not_called()
    session.daemon.start.assert_not_called()
    session.app_link.request.side_effect = LiveConnectionLost("closed")
    with pytest.raises(LiveConnectionLost, match="closed"):
        session.shot(ShotRequest("registered", tmp_path / "out.png"))
    emulator.ensure.assert_not_called()
    assert session.reattach() is ReattachOutcome.RELAUNCHED
    assert not session._external
    assert session.app_link.daemon is session.daemon
    session.daemon.start.assert_called_once()


def test_stop_external_session_cleans_up_without_daemon_stop(tmp_path: Path) -> None:
    session, emulator = make_session(tmp_path)
    session._external = True
    session.stop()
    assert not session._external
    session.server.close.assert_called_once()
    emulator.stop.assert_called_once()
    session.daemon.stop.assert_not_called()
