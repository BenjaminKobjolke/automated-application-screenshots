"""Tests for target-specific timeouts on detached session startup."""

import io
from unittest.mock import MagicMock

import pytest

from screenshot_tool import live_detached
from screenshot_tool.emulator_claim import OwnedClaim
from screenshot_tool.live_cli import LiveCLI
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_control import ControlServer, SessionFile
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.live_session import LiveSession


@pytest.mark.parametrize(
    ("target", "stages"),
    [(LiveTarget.ANDROID_EMULATOR, 4), (LiveTarget.WINDOWS, 2)],
)
def test_start_reply_timeout_accounts_for_target_start_stages(target, stages, tmp_path):
    settings = LiveSettings(target=target, port=8766, project_dir=tmp_path, start_timeout=10)

    assert live_detached.start_reply_timeout(settings) == 10 * stages + 60


def test_android_shot_reply_timeout_covers_recovery_after_former_limit(tmp_path):
    settings = LiveSettings(
        target=LiveTarget.ANDROID_EMULATOR,
        port=8766,
        project_dir=tmp_path,
        start_timeout=30,
    )

    timeout = live_detached.shot_reply_timeout(settings)

    assert timeout == 360
    assert timeout > 181.9


def test_start_uses_target_timeout_for_start_reply(monkeypatch, tmp_path):
    settings = LiveSettings(
        target=LiveTarget.ANDROID_EMULATOR,
        port=8766,
        project_dir=tmp_path,
        start_timeout=10,
    )
    process = MagicMock()
    process.stdin = io.BytesIO()
    session_file = SessionFile(
        port=1234, token="token", pid=123, reply_timeout=70, shot_reply_timeout=90
    )
    monkeypatch.setattr(live_detached, "spawn_server", lambda *_args: process)
    monkeypatch.setattr(live_detached, "_is_server_process", lambda _pid: False)
    monkeypatch.setattr(SessionFile, "read", lambda _folder: session_file)
    send = MagicMock(return_value={"ok": True, "device": "emulator-5554"})
    monkeypatch.setattr(live_detached, "send_line", send)

    result = live_detached.start(tmp_path / "session", settings, io.StringIO())

    assert result == 0
    send.assert_called_once_with(tmp_path / "session", '{"command":"start"}', timeout=100.0)


def test_serve_uses_start_timeout_and_session_folder_for_logs(monkeypatch, tmp_path):
    settings = LiveSettings(
        target=LiveTarget.ANDROID_EMULATOR,
        port=8766,
        project_dir=tmp_path,
        start_timeout=10,
    )
    server = MagicMock()
    server.port = 1234
    cli = MagicMock()
    written = []
    monkeypatch.setattr(live_detached, "ControlServer", lambda: server)
    monkeypatch.setattr(live_detached, "LiveCLI", lambda _session, _stdin, _stdout: cli)
    monkeypatch.setattr(live_detached, "LiveSession", MagicMock())
    monkeypatch.setattr(
        SessionFile, "write", lambda session_file, _directory: written.append(session_file)
    )
    monkeypatch.setattr(SessionFile, "remove", lambda _directory: None)

    assert live_detached.serve(tmp_path / "session", settings) == 0

    assert written[0].reply_timeout == 100
    assert written[0].shot_reply_timeout == 200
    live_detached.LiveSession.assert_called_once_with(settings, log_dir=tmp_path / "session")
    cli.stop.assert_called_once_with()


def test_serve_passes_current_generation_claim_into_live_session(monkeypatch, tmp_path):
    settings = LiveSettings(
        target=LiveTarget.ANDROID_EMULATOR,
        port=8766,
        project_dir=tmp_path,
        start_timeout=10,
    )
    folder = tmp_path / "session"
    owner_session = OwnedSession("caller-a", "generation-a", "Pixel_9_Demos", folder)
    assert owner_session.create_owner_record()
    reservations = ReservationStore(tmp_path / "reservations")
    reservations.acquire("Pixel_9_Demos", "caller-a", "generation-a", folder)
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(reservations.directory))
    server = MagicMock(spec=ControlServer)
    server.port = 1234
    cli = MagicMock(spec=LiveCLI)
    monkeypatch.setattr(live_detached, "ControlServer", lambda: server)
    monkeypatch.setattr(live_detached, "LiveCLI", lambda _session, _stdin, _stdout: cli)
    live_session = MagicMock(spec=LiveSession)
    monkeypatch.setattr(live_detached, "LiveSession", live_session)
    monkeypatch.setattr(SessionFile, "write", lambda *_args: None)
    monkeypatch.setattr(SessionFile, "remove", lambda *_args: None)

    assert live_detached.serve(folder, settings, "generation-a") == 0

    kwargs = live_session.call_args.kwargs
    claim = kwargs["claim"]
    assert isinstance(claim, OwnedClaim)
    assert claim.generation == "generation-a"
    assert claim.avd == "Pixel_9_Demos"
    assert claim.store.directory == reservations.directory


def test_serve_rejects_generation_without_matching_owner_record(monkeypatch, tmp_path):
    settings = LiveSettings(target=LiveTarget.ANDROID_EMULATOR, port=8766, project_dir=tmp_path)
    server = MagicMock()
    monkeypatch.setattr(live_detached, "ControlServer", lambda: server)

    with pytest.raises(live_detached.LiveError, match="generation fenced"):
        live_detached.serve(tmp_path / "session", settings, "generation-a")

    server.serve.assert_not_called()
