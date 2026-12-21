"""Ownership fences for detached live-session commands."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import MagicMock

from screenshot_tool import live_detached, live_owned_start
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_owned_cleanup import OwnedCleanupResult
from screenshot_tool.live_ownership import OWNER_ENV, LiveOwner, OwnedSession
from screenshot_tool.live_reservations import ReservationStore


def _settings(tmp_path: Path) -> LiveSettings:
    return LiveSettings(
        target=LiveTarget.ANDROID_EMULATOR,
        port=8766,
        avd="Pixel_9_Demos",
        project_dir=tmp_path,
    )


def _owned(folder: Path, reservations: Path, owner: str = "caller-a") -> None:
    OwnedSession(owner, "generation-a", "Pixel_9_Demos", folder).create_owner_record()
    ReservationStore(reservations).acquire(
        "Pixel_9_Demos", owner, "generation-a", folder
    )


def test_owned_start_delegates_to_owned_start_module(monkeypatch, tmp_path):
    monkeypatch.setenv(OWNER_ENV, "caller-a")
    output = io.StringIO()
    owned_start = MagicMock(spec=live_owned_start.start_owned, return_value=4)
    monkeypatch.setattr(live_owned_start, "start_owned", owned_start)

    result = live_detached.start(tmp_path / "session", _settings(tmp_path), output)

    assert result == 4
    assert owned_start.call_args.args[:3] == (
        tmp_path / "session",
        _settings(tmp_path),
        LiveOwner("caller-a"),
    )


def test_owned_start_request_is_forwarded_only_with_an_owner(monkeypatch, tmp_path):
    from screenshot_tool.live_acquisition_types import OwnedStartRequest

    request = OwnedStartRequest("attempt-1", "app-generation-1", 1, "Pixel_9_Demos")
    owned_start = MagicMock(spec=live_owned_start.start_owned, return_value=0)
    monkeypatch.setattr(live_owned_start, "start_owned", owned_start)
    monkeypatch.delenv(OWNER_ENV, raising=False)
    output = io.StringIO()

    refused = live_detached.start(tmp_path / "session", _settings(tmp_path), output, owned_request=request)
    monkeypatch.setenv(OWNER_ENV, "caller-a")
    started = live_detached.start(tmp_path / "session", _settings(tmp_path), io.StringIO(), owned_request=request)

    assert refused == 4
    assert json.loads(output.getvalue()) == {"ok": False, "reason": "invalid_owner"}
    assert not (tmp_path / "session").exists()
    assert started == 0
    assert owned_start.call_count == 1
    assert owned_start.call_args.kwargs["request"] is request


def test_ordinary_start_refuses_an_owned_folder_without_removing_records(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    reservations = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(reservations))
    _owned(folder, reservations)
    owner_record = folder / "live-owner.json"
    original = owner_record.read_bytes()
    output = io.StringIO()

    result = live_detached.start(folder, _settings(tmp_path), output)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "folder_in_use"
    assert owner_record.read_bytes() == original


def test_ordinary_start_refuses_a_recovery_sidecar_without_removing_it(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    folder.mkdir()
    sidecar = folder / "live-recovery.json"
    sidecar.write_text("pending recovery", encoding="utf-8")
    before = sidecar.read_bytes()
    start_server = MagicMock(spec=live_owned_start.spawn_server)
    monkeypatch.setattr(live_owned_start, "spawn_server", start_server)
    output = io.StringIO()

    result = live_detached.start(folder, _settings(tmp_path), output)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "folder_in_use"
    assert sidecar.read_bytes() == before
    start_server.assert_not_called()


def test_send_with_wrong_owner_is_a_noop(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    reservations = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(reservations))
    monkeypatch.setenv(OWNER_ENV, "caller-b")
    _owned(folder, reservations)
    send = MagicMock(spec=live_detached.send_line)
    monkeypatch.setattr(live_detached, "send_line", send)
    output = io.StringIO()

    result = live_detached.send(folder, '{"command":"read_text"}', output)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "not_owner"
    send.assert_not_called()


def test_control_access_refuses_while_recovery_sidecar_exists(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    folder.mkdir()
    (folder / "live-recovery.json").write_text("pending", encoding="utf-8")
    monkeypatch.setenv(OWNER_ENV, "caller-a")
    send = MagicMock(spec=live_detached.send_line)
    monkeypatch.setattr(live_detached, "send_line", send)
    output = io.StringIO()

    result = live_detached.send(folder, '{"command":"read_text"}', output)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "not_owner"
    send.assert_not_called()


def test_legacy_stop_refuses_while_recovery_sidecar_exists(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    reservations = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(reservations))
    monkeypatch.setenv(OWNER_ENV, "caller-a")
    _owned(folder, reservations)
    (folder / "live-recovery.json").write_text("pending", encoding="utf-8")
    send = MagicMock(spec=live_detached.send_line)
    monkeypatch.setattr(live_detached, "send_line", send)
    output = io.StringIO()

    result = live_detached.stop(folder, output)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "not_owner"
    send.assert_not_called()


def test_send_with_matching_owner_and_current_generation_is_delivered(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    reservations = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(reservations))
    monkeypatch.setenv(OWNER_ENV, "caller-a")
    _owned(folder, reservations)
    expected = {"ok": True, "text": "hello"}
    send = MagicMock(spec=live_detached.send_line, return_value=expected)
    monkeypatch.setattr(live_detached, "send_line", send)
    output = io.StringIO()

    result = live_detached.send(folder, '{"command":"read_text"}', output)

    assert result == 0
    assert json.loads(output.getvalue()) == expected
    send.assert_called_once_with(folder, '{"command":"read_text"}')


def test_owner_cannot_send_to_an_ordinary_session(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    folder.mkdir()
    monkeypatch.setenv(OWNER_ENV, "caller-a")
    session = SessionFile(1234, "secret", 123, 10)
    monkeypatch.setattr(SessionFile, "read", lambda _folder: session)
    send = MagicMock(spec=live_detached.send_line)
    monkeypatch.setattr(live_detached, "send_line", send)
    output = io.StringIO()

    result = live_detached.send(folder, '{"command":"read_text"}', output)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "not_owned_session"
    send.assert_not_called()


def test_stop_with_matching_owner_runs_generation_cleanup(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    reservations = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(reservations))
    monkeypatch.setenv(OWNER_ENV, "caller-a")
    _owned(folder, reservations)
    cleanup = MagicMock(
        spec=live_detached.cleanup_owned,
        return_value=OwnedCleanupResult(True, "stopped", "owned_resources_cleaned"),
    )
    monkeypatch.setattr(live_detached, "cleanup_owned", cleanup)
    output = io.StringIO()

    result = live_detached.stop(folder, output)

    assert result == 0
    assert json.loads(output.getvalue())["action"] == "stopped"
    cleanup.assert_called_once()


def test_missing_reservation_is_stale_generation_and_delivers_nothing(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    reservations = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(reservations))
    monkeypatch.setenv(OWNER_ENV, "caller-a")
    OwnedSession("caller-a", "generation-a", "Pixel_9_Demos", folder).create_owner_record()
    send = MagicMock(spec=live_detached.send_line)
    monkeypatch.setattr(live_detached, "send_line", send)
    output = io.StringIO()

    result = live_detached.send(folder, '{"command":"read_text"}', output)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "stale_generation"
    send.assert_not_called()
