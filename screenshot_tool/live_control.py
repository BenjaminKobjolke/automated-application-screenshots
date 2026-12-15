"""Token-protected loopback control channel for detached live sessions."""

from __future__ import annotations

import hmac
import json
import socket
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from .live_session_file import SessionFile

if TYPE_CHECKING:
    from .live_cli import LiveCLI
    from .process_tree import ProcessIdentity

_CONNECTION_TIMEOUT = 10.0
_CONNECT_TIMEOUT = 5.0


def session_bound_to(session: SessionFile | None, server: ProcessIdentity | None) -> bool:
    """Whether a session file was written by exactly the recorded server process."""
    return session is not None and server is not None and session.pid == server.pid


class SessionGone(Exception):
    """The detached live session is missing or cannot answer requests."""


class ControlServer:
    """Serve one authenticated JSON command per loopback connection."""

    def __init__(self) -> None:
        self._server = socket.create_server(("127.0.0.1", 0))
        self._server.settimeout(0.5)
        self._closed = threading.Event()

    @property
    def port(self) -> int:
        """Return the ephemeral loopback port this server listens on."""
        return int(self._server.getsockname()[1])

    def serve(self, cli: LiveCLI, token: str) -> None:
        """Accept authenticated requests until the CLI handles ``stop``."""
        try:
            while not self._closed.is_set():
                try:
                    connection, _ = self._server.accept()
                except TimeoutError:
                    continue
                with connection:
                    connection.settimeout(_CONNECTION_TIMEOUT)
                    try:
                        received = _receive_lines(connection, 2)
                        supplied_token = received[0].decode("utf-8").rstrip("\r")
                        line = received[1].decode("utf-8").rstrip("\r")
                        if not hmac.compare_digest(supplied_token, token):
                            response = {"ok": False, "error": "invalid session token"}
                            keep_going = True
                        else:
                            reply = cli.respond(line)
                            response = reply.response
                            keep_going = reply.keep_going
                        connection.sendall(
                            json.dumps(response, separators=(",", ":")).encode("utf-8") + b"\n"
                        )
                        if not keep_going:
                            return
                    except (OSError, UnicodeError, TimeoutError):
                        continue
        finally:
            self.close()

    def close(self) -> None:
        """Stop accepting new requests."""
        if not self._closed.is_set():
            self._closed.set()
            self._server.close()


def send_line(
    folder: str | Path,
    line: str,
    timeout: float | None = None,
    *,
    expected_session: SessionFile | None = None,
) -> dict[str, object]:
    """Send one command to a session and return its JSON response."""
    session = SessionFile.read(folder)
    if session is None:
        raise SessionGone(f"no live session in {folder}")
    if expected_session is not None and session != expected_session:
        raise SessionGone(f"live session in {folder} changed before dispatch")
    if expected_session is not None:
        session = expected_session
    try:
        with socket.create_connection(
            ("127.0.0.1", session.port), timeout=_CONNECT_TIMEOUT
        ) as connection:
            connection.settimeout(
                _select_reply_timeout(session, line) if timeout is None else timeout
            )
            request = session.token.encode("utf-8") + b"\n" + line.encode("utf-8") + b"\n"
            connection.sendall(request)
            response_line = _receive_lines(connection, 1)[0]
    except (ConnectionError, OSError, TimeoutError) as error:
        if isinstance(error, (TimeoutError, socket.timeout)):
            message = f"timed out waiting for live session in {folder}"
        elif isinstance(error, (ConnectionRefusedError, ConnectionAbortedError)):
            message = f"live session in {folder} is not running"
        else:
            message = f"live session in {folder} closed before replying"
        raise SessionGone(message) from error
    try:
        response = json.loads(response_line)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise SessionGone(f"live session in {folder} returned an invalid reply") from error
    if not isinstance(response, dict):
        raise SessionGone(f"live session in {folder} returned an invalid reply")
    if response.get("error") == "invalid session token":
        raise SessionGone(f"live session in {folder} rejected its session token")
    return response


def _select_reply_timeout(session: SessionFile, line: str) -> float:
    """Use the longer persisted budget only for shot commands."""
    try:
        request = json.loads(line)
    except (UnicodeError, json.JSONDecodeError):
        return session.reply_timeout
    if isinstance(request, dict) and request.get("command") == "shot":
        return session.shot_reply_timeout or session.reply_timeout
    return session.reply_timeout


def _receive_lines(connection: socket.socket, count: int) -> list[bytes]:
    """Read exactly ``count`` newline-terminated protocol lines."""
    buffer = bytearray()
    lines: list[bytes] = []
    while len(lines) < count:
        chunk = connection.recv(4096)
        if not chunk:
            raise ConnectionError("control connection closed before the reply was complete")
        buffer.extend(chunk)
        while b"\n" in buffer and len(lines) < count:
            newline = buffer.index(b"\n")
            lines.append(bytes(buffer[:newline]))
            del buffer[: newline + 1]
    return lines
