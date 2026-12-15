"""Read and write persisted connection details for detached live sessions."""

from __future__ import annotations

import json
import math
import os
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

_SESSION_FILE = "live-session.json"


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
        except (
            OSError,
            UnicodeError,
            json.JSONDecodeError,
            KeyError,
            TypeError,
            ValueError,
            OverflowError,  # math.isfinite/float on a huge JSON integer
        ):
            return None

    @staticmethod
    def remove(folder: str | Path) -> None:
        """Remove the session file if it exists."""
        with suppress(FileNotFoundError):
            (Path(folder) / _SESSION_FILE).unlink()
