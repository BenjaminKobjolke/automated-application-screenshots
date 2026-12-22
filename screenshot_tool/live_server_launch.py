"""Spawn a detached live server and follow it until its session file exists."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

from screenshot_tool.live_config import LiveSettings
from screenshot_tool.live_control import SessionFile, SessionGone

_SESSION_FILE_TIMEOUT = 10.0
_POLL_SECONDS = 0.05


def spawn_server(
    command: list[str], working_directory: Path, log: BinaryIO
) -> subprocess.Popen[bytes]:
    """Spawn a detached live server, shared by ordinary and owned starts."""
    options: dict[str, object] = {
        "args": command,
        "cwd": working_directory,
        "stdin": subprocess.PIPE,
        "stdout": log,
        "stderr": subprocess.STDOUT,
        "close_fds": True,
    }
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(**options, creationflags=flags)
        except OSError:
            return subprocess.Popen(**options, creationflags=subprocess.CREATE_NO_WINDOW)
    return subprocess.Popen(**options, start_new_session=True)


def send_settings(process: subprocess.Popen[bytes], settings: LiveSettings) -> None:
    """Hand the server its settings over stdin, then close the pipe."""
    from screenshot_tool.live_settings_data import settings_to_data

    if process.stdin is None:
        raise OSError("detached server settings pipe was not created")
    settings_line = json.dumps(settings_to_data(settings), separators=(",", ":"))
    process.stdin.write(settings_line.encode("utf-8") + b"\n")
    process.stdin.close()


def await_session_file(directory: Path, process: subprocess.Popen[bytes]) -> SessionFile:
    """Wait for a spawned server to write its session file, failing if it exits first."""
    deadline = time.monotonic() + _SESSION_FILE_TIMEOUT
    while time.monotonic() < deadline:
        session = SessionFile.read(directory)
        if session is not None:
            return session
        if process.poll() is not None:
            raise SessionGone("live session server exited before becoming ready")
        time.sleep(_POLL_SECONDS)
    raise SessionGone("timed out waiting for the live session server to become ready")


def terminate_child(process: subprocess.Popen[bytes]) -> None:
    """Use the still-held child handle when identity persistence itself failed."""
    if process.poll() is None:
        with suppress(OSError, subprocess.SubprocessError):
            process.kill()
            process.wait(timeout=5)
