"""Manage one-shot control calls to a detached Flutter live session."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from typing import TextIO

import psutil

from . import live_owned_start
from .emulator_claim import OwnedClaim
from .live_cli import LiveCLI
from .live_config import LiveSettings, LiveTarget
from .live_control import ControlServer, SessionFile, SessionGone, send_line
from .live_owned_access import owned_access
from .live_owned_cleanup import cleanup_owned
from .live_owned_start import owner_from_environment, spawn_server
from .live_ownership import (
    EXIT_REFUSED,
    REASON_FOLDER_IN_USE,
    REASON_INVALID_OWNER,
    REASON_RESERVED,
    OwnedSession,
)
from .live_reservations import ReservationStore
from .live_session import LiveSession
from .live_settings_data import settings_from_data, settings_to_data
from .live_types import LiveError
from .process_tree import kill_process_tree

_SESSION_FILE_TIMEOUT = 10.0
_RECOVERY_FILE_NAME = "live-recovery.json"
_SERVER_MODULE = "screenshot_tool.live_detached"
_ANDROID_START_STAGES = 4
_OTHER_START_STAGES = 2
_START_REPLY_MARGIN_SECONDS = 60


def start(folder: str | Path, settings: LiveSettings, output: TextIO | None = None) -> int:
    """Start a detached live session and print its successful start reply."""
    directory = Path(folder).expanduser().resolve()
    try:
        owner = owner_from_environment()
    except ValueError:
        return _refusal(REASON_INVALID_OWNER, output)
    if owner is not None:
        return live_owned_start.start_owned(directory, settings, owner, output)
    blocker = _ordinary_start_blocker(directory, settings)
    if blocker is not None:
        return _refusal(blocker, output)
    session = SessionFile.read(directory)
    if session is not None and _is_server_process(session.pid):
        return _write_response(
            {"ok": False, "error": f"a live session already exists in {directory}"}, output, 1
        )
    SessionFile.remove(directory)
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / "live.log"
    command = [sys.executable, "-m", _SERVER_MODULE, "--serve", str(directory)]
    process: subprocess.Popen[bytes] | None = None
    try:
        with log_path.open("ab") as log:
            process = spawn_server(command, Path.cwd(), log)
            if process.stdin is None:
                raise OSError("detached server settings pipe was not created")
            settings_line = json.dumps(settings_to_data(settings), separators=(",", ":"))
            process.stdin.write(settings_line.encode("utf-8") + b"\n")
            process.stdin.close()
        session = live_owned_start.await_session_file(directory, process)
        response = send_line(
            directory, '{"command":"start"}', timeout=start_reply_timeout(settings)
        )
        if response.get("ok") is True:
            return _write_response(response, output, 0)
        _stop_or_kill(directory, session)
        return _write_response(response, output, 1)
    except (OSError, SessionGone, ValueError) as error:
        if process is not None:
            with suppress(Exception):
                kill_process_tree(process.pid)
        SessionFile.remove(directory)
        return _write_response({"ok": False, "error": str(error)}, output, 1)


def send(folder: str | Path, line: str, output: TextIO | None = None) -> int:
    """Send one JSON-lines command and map its response to the CLI exit code."""
    _, _, reason = owned_access(folder)
    if reason is not None:
        return _refusal(reason, output)
    try:
        response = send_line(folder, line)
    except SessionGone as error:
        return _write_response({"ok": False, "error": str(error)}, output, 3)
    return _write_response(response, output, 0 if response.get("ok") is True else 1)


def start_reply_timeout(settings: LiveSettings) -> float:
    """Allow one timeout per bounded startup stage, plus the existing margin."""
    # Android adds adb serial and emulator boot waits before Flutter and app connection/reset.
    stages = (
        _ANDROID_START_STAGES
        if settings.target is LiveTarget.ANDROID_EMULATOR
        else _OTHER_START_STAGES
    )
    return float(settings.start_timeout * stages + _START_REPLY_MARGIN_SECONDS)


def shot_reply_timeout(settings: LiveSettings) -> float:
    """Allow an Android shot to reconnect, relaunch Flutter, and retry once."""
    reply_timeout = start_reply_timeout(settings)
    if settings.target is not LiveTarget.ANDROID_EMULATOR:
        return reply_timeout
    recovery_timeout = settings.start_timeout * _ANDROID_START_STAGES
    return float(reply_timeout + recovery_timeout + _START_REPLY_MARGIN_SECONDS)


def stop(folder: str | Path, output: TextIO | None = None) -> int:
    """Stop a session, falling back to guarded process-tree cleanup."""
    owner, owned_session, reason = owned_access(folder)
    if reason is not None:
        return _refusal(reason, output)
    if owned_session is not None and owner is not None:
        result = cleanup_owned(folder, owner, expected_generation=owned_session.generation)
        return _write_response(result.to_data(), output, result.exit_code)
    session = SessionFile.read(folder)
    if session is None:
        SessionFile.remove(folder)
        return _write_response({"ok": True, "stopped": False}, output, 0)
    try:
        response = send_line(folder, '{"command":"stop"}')
        if response.get("ok") is True:
            if _is_server_process(session.pid):
                with suppress(psutil.NoSuchProcess):
                    try:
                        psutil.Process(session.pid).wait(timeout=_SESSION_FILE_TIMEOUT)
                    except psutil.TimeoutExpired:
                        _stop_or_kill(folder, session)
            SessionFile.remove(folder)
            return _write_response({"ok": True, "stopped": True}, output, 0)
    except SessionGone:
        pass
    _stop_or_kill(folder, session)
    SessionFile.remove(folder)
    return _write_response({"ok": True, "stopped": True}, output, 0)


def serve(
    folder: str | Path,
    settings: LiveSettings,
    generation: str | None = None,
) -> int:
    """Run the background live session and its authenticated control server."""
    directory = Path(folder)
    claim = None
    if generation is not None:
        owner_record = OwnedSession.read_owner_record(directory)
        if owner_record is None or owner_record.generation != generation:
            raise LiveError("generation fenced")
        claim = OwnedClaim(ReservationStore(), generation, owner_record.avd)
        claim.current()
    directory.mkdir(parents=True, exist_ok=True)
    server = ControlServer()
    token = secrets.token_urlsafe(32)
    timeout = start_reply_timeout(settings)
    shot_timeout = shot_reply_timeout(settings)
    SessionFile(server.port, token, os.getpid(), timeout, shot_timeout).write(directory)
    session = (
        LiveSession(settings, log_dir=directory, claim=claim)
        if claim is not None
        else LiveSession(settings, log_dir=directory)
    )
    cli = LiveCLI(session, sys.stdin, sys.stdout)
    try:
        server.serve(cli, token)
    finally:
        cli.stop()
        SessionFile.remove(directory)
        server.close()
    return 0


def _stop_or_kill(folder: str | Path, session: SessionFile) -> None:
    with suppress(SessionGone):
        send_line(folder, '{"command":"stop"}')
    if _is_server_process(session.pid):
        kill_process_tree(session.pid)
    SessionFile.remove(folder)


def _ordinary_start_blocker(directory: Path, settings: LiveSettings) -> str | None:
    """Return the existing ownership/reservation refusal before ordinary startup."""
    if (directory / _RECOVERY_FILE_NAME).exists():
        return REASON_FOLDER_IN_USE
    if (directory / "live-owner.json").exists():
        return REASON_FOLDER_IN_USE
    if settings.avd and ReservationStore().held_avd(settings.avd) is not None:
        return REASON_RESERVED
    return None


def _is_server_process(pid: int) -> bool:
    """Only kill a pid whose command line identifies our detached server."""
    try:
        command = psutil.Process(pid).cmdline()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    return "-m" in command and _SERVER_MODULE in command and "--serve" in command


def _write_response(response: dict[str, object], output: TextIO | None, exit_code: int) -> int:
    stream = output if output is not None else sys.stdout
    stream.write(json.dumps(response, separators=(",", ":")) + "\n")
    stream.flush()
    return exit_code


def _refusal(reason: str, output: TextIO | None) -> int:
    return _write_response({"ok": False, "reason": reason}, output, EXIT_REFUSED)


def _main() -> int:
    if len(sys.argv) not in {3, 5} or sys.argv[1] != "--serve":
        return 2
    generation: str | None = None
    if len(sys.argv) == 5:
        if sys.argv[3] != "--generation" or not sys.argv[4]:
            return 2
        generation = sys.argv[4]
    try:
        settings_line = sys.stdin.readline()
        if not settings_line:
            raise ValueError("detached live settings were not provided")
        settings = settings_from_data(settings_line)
        return serve(sys.argv[2], settings, generation)
    except Exception as error:
        sys.stderr.write(f"detached live session failed: {error}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(_main())
