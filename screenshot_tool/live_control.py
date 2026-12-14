"""Token-protected loopback control channel for detached live sessions."""

from __future__ import annotations

import hmac
import json
import math
import os
import socket
import tempfile
import threading
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .live_cli import LiveCLI
    from .process_tree import ProcessIdentity

_SESSION_FILE = "live-session.json"
_CONNECTION_TIMEOUT = 10.0
_CONNECT_TIMEOUT = 5.0


def session_bound_to(session: SessionFile | None, server: ProcessIdentity | None) -> bool:
    """Whether a session file was written by exactly the recorded server process."""
    return session is not None and server is not None and session.pid == server.pid


class SessionGone(Exception):
    """The detached live session is missing or cannot answer requests."""


@dataclass(frozen=True)
class SessionFile:
    """Connection details persisted in the caller-selected session folder."""

    port: int
    token: str
    pid: int
    reply_timeout: float
    shot_reply_timeout: float | None = None

    def write(self, folder: str | Path) -> None:
        """Atomically write this session's control details."""
        directory = Path(folder)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / _SESSION_FILE
        temporary: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=directory, delete=False
            ) as stream:
                temporary = stream.name
                json.dump(
                    {
                        "port": self.port,
                        "token": self.token,
                        "pid": self.pid,
                        "reply_timeout": self.reply_timeout,
                        "shot_reply_timeout": self.shot_reply_timeout,
                    },
                    stream,
                    separators=(",", ":"),
                )
                stream.write("\n")
            os.replace(temporary, path)
        finally:
            if temporary is not None and os.path.exists(temporary):
                os.unlink(temporary)

    @classmethod
    def read(cls, folder: str | Path) -> SessionFile | None:
        """Read a valid session file, tolerating missing or malformed data."""
        try:
            data = json.loads((Path(folder) / _SESSION_FILE).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            port, token, pid, reply_timeout = (
                data["port"],
                data["token"],
                data["pid"],
                data["reply_timeout"],
            )
            shot_reply_timeout = data.get("shot_reply_timeout", reply_timeout)
            valid_port = isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535
            valid_token = isinstance(token, str) and bool(token)
            valid_pid = isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
            valid_timeout = (
                isinstance(reply_timeout, (int, float))
                and not isinstance(reply_timeout, bool)
                and math.isfinite(reply_timeout)
                and reply_timeout > 0
            )
            valid_shot_timeout = shot_reply_timeout is None or (
                isinstance(shot_reply_timeout, (int, float))
                and not isinstance(shot_reply_timeout, bool)
                and math.isfinite(shot_reply_timeout)
                and shot_reply_timeout > 0
            )
            if not (
                valid_port and valid_token and valid_pid and valid_timeout and valid_shot_timeout
            ):
                return None
            return cls(
                port,
                token,
                pid,
                float(reply_timeout),
                float(shot_reply_timeout) if shot_reply_timeout is not None else None,
            )
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def remove(folder: str | Path) -> None:
        """Remove the session file if it exists."""
        with suppress(FileNotFoundError):
            (Path(folder) / _SESSION_FILE).unlink()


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
