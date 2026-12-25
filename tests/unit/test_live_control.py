"""Tests for the detached live-session control channel."""

from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path
from typing import Any
from unittest.mock import ANY, Mock

import pytest

from screenshot_tool.live_cli import LiveReply
from screenshot_tool.live_control import ControlServer, SessionFile, SessionGone, send_line


def test_session_removal_preserves_a_replaced_snapshot(tmp_path: Path) -> None:
    original = SessionFile(1234, "old-token", 123, 5.0)
    replacement = SessionFile(1235, "new-token", 456, 5.0)
    original.write(tmp_path)
    replacement.write(tmp_path)

    assert SessionFile.remove_if_matches(tmp_path, original) is False
    assert SessionFile.read(tmp_path) == replacement


def test_session_removal_preserves_a_session_published_after_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = SessionFile(1234, "old-token", 123, 5.0)
    replacement = SessionFile(1235, "new-token", 456, 5.0)
    original.write(tmp_path)

    def read_then_replace(_folder: str | Path) -> SessionFile:
        replacement.write(tmp_path)
        return original

    with monkeypatch.context() as patched:
        patched.setattr(SessionFile, "read", staticmethod(read_then_replace))
        assert SessionFile.remove_if_matches(tmp_path, original) is False

    assert SessionFile.read(tmp_path) == replacement
    assert [path.name for path in tmp_path.iterdir()] == ["live-session.json"]


def test_session_removal_never_restores_over_a_newer_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = SessionFile(1234, "old-token", 123, 5.0)
    replacement = SessionFile(1235, "new-token", 456, 5.0)
    newest = SessionFile(1236, "newest-token", 789, 5.0)
    replacement.write(tmp_path)
    link = os.link

    def publish_then_link(source: Path, target: Path) -> None:
        newest.write(tmp_path)
        link(source, target)

    with monkeypatch.context() as patched:
        patched.setattr(SessionFile, "read", staticmethod(lambda _folder: original))
        patched.setattr(os, "link", publish_then_link)
        assert SessionFile.remove_if_matches(tmp_path, original) is False

    assert SessionFile.read(tmp_path) == newest
    assert [path.name for path in tmp_path.iterdir()] == ["live-session.json"]


def test_session_removal_leaves_nothing_behind(tmp_path: Path) -> None:
    session = SessionFile(1234, "token", 123, 5.0)
    session.write(tmp_path)

    assert SessionFile.remove_if_matches(tmp_path, session) is True
    assert list(tmp_path.iterdir()) == []


def test_session_file_round_trip_and_remove(tmp_path: Path) -> None:
    session = SessionFile(
        port=43210,
        token="session-token",
        pid=1234,
        reply_timeout=70.0,
        shot_reply_timeout=120.0,
    )

    session.write(tmp_path)

    assert SessionFile.read(tmp_path) == session
    assert (tmp_path / "live-session.json").is_file()
    SessionFile.remove(tmp_path)
    assert not (tmp_path / "live-session.json").exists()


@pytest.mark.parametrize(
    ("line", "expected_timeout"),
    [
        ('{"command":"shot"}', 120.0),
        ('{"command":"screens"}', 70.0),
    ],
)
def test_send_line_selects_shot_timeout_only_for_shot(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    line: str,
    expected_timeout: float,
) -> None:
    session = SessionFile(
        port=43210,
        token="session-token",
        pid=1234,
        reply_timeout=70.0,
        shot_reply_timeout=120.0,
    )

    class FakeConnection:
        timeout: float | None = None

        def __enter__(self) -> FakeConnection:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def settimeout(self, timeout: float) -> None:
            self.timeout = timeout

        def sendall(self, _request: bytes) -> None:
            return None

    connection = FakeConnection()
    monkeypatch.setattr(SessionFile, "read", lambda _folder: session)
    monkeypatch.setattr(
        "screenshot_tool.live_control.socket.create_connection",
        lambda *_args, **_kwargs: connection,
    )
    monkeypatch.setattr(
        "screenshot_tool.live_control._receive_lines", lambda _connection, _count: [b'{"ok":true}']
    )

    assert send_line(tmp_path, line) == {"ok": True}
    assert connection.timeout == expected_timeout


@pytest.mark.parametrize("contents", [None, "not json", "{}", '{"port":"bad"}'])
def test_session_file_missing_or_malformed_returns_none(
    tmp_path: Path, contents: str | None
) -> None:
    if contents is not None:
        (tmp_path / "live-session.json").write_text(contents, encoding="utf-8")

    assert SessionFile.read(tmp_path) is None


def test_send_line_without_session_raises_session_gone(tmp_path: Path) -> None:
    with pytest.raises(SessionGone, match="no live session"):
        send_line(tmp_path, '{"command":"stop"}')


def test_send_line_refuses_session_changed_after_owned_identity_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from screenshot_tool import live_control

    expected = SessionFile(1234, "expected-token", 42, 5.0)
    replacement = SessionFile(5678, "replacement-token", 99, 5.0)
    monkeypatch.setattr(SessionFile, "read", lambda _folder: replacement)
    monkeypatch.setattr(
        live_control.socket,
        "create_connection",
        lambda *_args, **_kwargs: pytest.fail("stale session connection attempted"),
    )

    with pytest.raises(SessionGone):
        send_line(
            tmp_path,
            '{"command":"stop"}',
            expected_session=expected,
        )


def test_send_line_to_closed_port_raises_session_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = SessionFile(43210, "secret", 1234, 0.1)
    session.write(tmp_path)
    refused = Mock(spec=socket.create_connection, side_effect=ConnectionRefusedError)
    monkeypatch.setattr("screenshot_tool.live_control.socket.create_connection", refused)

    with pytest.raises(SessionGone, match="not running"):
        send_line(tmp_path, '{"command":"stop"}')

    refused.assert_called_once_with(("127.0.0.1", session.port), timeout=ANY)


class _FakeCLI:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def respond(self, line: str) -> LiveReply:
        self.lines.append(line)
        keep_going = json.loads(line).get("command") != "stop"
        return LiveReply({"ok": True, "received": line}, keep_going)


def _request(port: int, token: str, line: str) -> dict[str, Any]:
    with socket.create_connection(("127.0.0.1", port), timeout=2) as connection:
        connection.sendall(f"{token}\n{line}\n".encode())
        response = bytearray()
        while b"\n" not in response:
            chunk = connection.recv(4096)
            if not chunk:
                break
            response.extend(chunk)
    return json.loads(response.split(b"\n", 1)[0])


def test_control_server_checks_token_and_ends_after_stop() -> None:
    server = ControlServer()
    cli = _FakeCLI()
    thread = threading.Thread(target=server.serve, args=(cli, "right-token"), daemon=True)
    thread.start()
    try:
        invalid = _request(server.port, "wrong-token", '{"command":"anything"}')
        assert invalid == {"ok": False, "error": "invalid session token"}
        assert cli.lines == []

        valid = _request(server.port, "right-token", '{"command":"screens"}')
        assert valid["ok"] is True
        assert cli.lines == ['{"command":"screens"}']

        stopped = _request(server.port, "right-token", '{"command":"stop"}')
        assert stopped["ok"] is True
        thread.join(timeout=2)
        assert not thread.is_alive()
        assert cli.lines[-1] == '{"command":"stop"}'
    finally:
        server.close()
        thread.join(timeout=2)
