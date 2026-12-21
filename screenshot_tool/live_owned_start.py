"""Start a detached Android session under an exclusive shared-caller claim."""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, TextIO

from screenshot_tool.live_acquisition_types import OwnedStartRequest
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_control import SessionFile, SessionGone, send_line
from screenshot_tool.live_owned_cleanup import OwnedCleanupResult, cleanup_owned
from screenshot_tool.live_ownership import (
    REASON_AVD_REQUIRED,
    REASON_FOLDER_IN_USE,
    REASON_INVALID_OWNER,
    REASON_OCCUPIED,
    REASON_RESERVED,
    LiveOwner,
    OwnedSession,
)
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.process_tree import ProcessIdentity

_SERVER_MODULE = "screenshot_tool.live_detached"
_SESSION_FILE_NAME = "live-session.json"
_RECOVERY_FILE_NAME = "live-recovery.json"
_SESSION_FILE_TIMEOUT = 10.0
_POLL_SECONDS = 0.05


def owner_from_environment() -> LiveOwner | None:
    """Return the validated opt-in owner, or ``None`` for ordinary mode."""
    return LiveOwner.from_environment()


def start_owned(
    folder: str | Path,
    settings: LiveSettings,
    owner: str | LiveOwner,
    output: TextIO | None = None,
    *,
    store: ReservationStore | None = None,
    request: OwnedStartRequest | None = None,
) -> int:
    """Claim the AVD and folder before spawning the generation-fenced server."""
    try:
        caller = LiveOwner.parse(owner.value if isinstance(owner, LiveOwner) else owner)
    except (TypeError, ValueError):
        return _refusal(REASON_INVALID_OWNER, output)
    if request is not None:
        from screenshot_tool.live_owned_start_receipt import OwnedStartContext, start_with_receipt

        directory = Path(folder).expanduser().resolve()
        context = OwnedStartContext(directory, settings, caller, store or ReservationStore(), request)
        return start_with_receipt(context, output)
    avd = settings.avd
    if settings.target is not LiveTarget.ANDROID_EMULATOR or not avd:
        return _refusal(REASON_AVD_REQUIRED, output)

    directory = Path(folder).expanduser().resolve()
    if folder_in_use(directory):
        return _refusal(REASON_FOLDER_IN_USE, output)

    reservations = store or ReservationStore()
    generation = secrets.token_hex(24)
    reservation = reservations.acquire(avd, caller.value, generation, directory)
    if reservation is None:
        return _refusal(REASON_RESERVED, output)

    owned = OwnedSession(caller.value, generation, avd, directory)
    refused = _claim_folder(owned, reservations, output)
    if refused is not None:
        return refused
    return launch_claimed(owned, settings, caller, reservations, output)


def launch_claimed(
    owned: OwnedSession,
    settings: LiveSettings,
    caller: LiveOwner,
    reservations: ReservationStore,
    output: TextIO | None,
) -> int:
    """Spawn the server for an already claimed generation and write one start reply."""
    directory, avd, generation = owned.folder, owned.avd, owned.generation
    process: subprocess.Popen[bytes] | None = None
    identity: ProcessIdentity | None = None
    try:
        log_path = directory / "live.log"
        command = [
            sys.executable,
            "-m",
            _SERVER_MODULE,
            "--serve",
            str(directory),
            "--generation",
            generation,
        ]
        with log_path.open("ab") as log:
            process = spawn_server(command, Path.cwd(), log)
            identity = ProcessIdentity.capture(process.pid, _SERVER_MODULE)
            if not reservations.update(avd, generation, server=identity):
                raise SessionGone("generation fenced after server launch")
            _send_settings(process, settings)

        session = await_session_file(directory, process)
        response = send_line(
            directory,
            '{"command":"start"}',
            timeout=session.reply_timeout,
        )
        if response.get("ok") is True:
            return _write_ready(reservations, owned, response, output)
        cleanup = _cleanup_after_failure(directory, caller, reservations, process, generation)
        return _write_failure(response, cleanup, output)
    except Exception as error:
        if process is not None and identity is None:
            _terminate_child(process)
        cleanup = _cleanup_after_failure(directory, caller, reservations, process, generation)
        return write_response(
            {
                "ok": False,
                "error": str(error),
                "cleanup": cleanup.to_data(),
            },
            output,
            1,
        )


def folder_in_use(directory: Path) -> bool:
    return any(
        (directory / name).exists()
        for name in ("live-owner.json", _SESSION_FILE_NAME, _RECOVERY_FILE_NAME)
    )


def _settings_data(settings: LiveSettings) -> dict[str, object]:
    from screenshot_tool.live_settings_data import settings_to_data

    return settings_to_data(settings)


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


def _send_settings(process: subprocess.Popen[bytes], settings: LiveSettings) -> None:
    """Hand the server its settings over stdin, then close the pipe."""
    if process.stdin is None:
        raise OSError("detached server settings pipe was not created")
    settings_line = json.dumps(_settings_data(settings), separators=(",", ":"))
    process.stdin.write(settings_line.encode("utf-8") + b"\n")
    process.stdin.close()


def _write_ready(
    reservations: ReservationStore,
    owned: OwnedSession,
    response: dict[str, object],
    output: TextIO | None,
) -> int:
    """Mark the generation ready and reply, unless cleanup fenced it meanwhile."""
    if not reservations.update(
        owned.avd, owned.generation, state=ReservationState.READY, ready=True
    ):
        raise SessionGone("generation fenced before ready reply")
    response.update(owner=owned.owner, generation=owned.generation, avd=owned.avd)
    return write_response(response, output, 0)


def _claim_folder(
    owned: OwnedSession, reservations: ReservationStore, output: TextIO | None
) -> int | None:
    """Write the owner record, releasing the reservation and replying when that fails."""
    try:
        if owned.create_owner_record():
            return None
        reservations.release(owned.avd, owned.generation)
        return _refusal(REASON_FOLDER_IN_USE, output)
    except OSError as error:
        reservations.release(owned.avd, owned.generation)
        return write_response({"ok": False, "error": str(error)}, output, 1)


def _write_failure(
    response: dict[str, object], cleanup: OwnedCleanupResult, output: TextIO | None
) -> int:
    """Reply with a failed start, marking a clean refusal of a foreign emulator as occupied."""
    failure = _failure_response(response, cleanup)
    if cleanup.ok and _is_occupied_error(response.get("error")):
        failure["reason"] = REASON_OCCUPIED
        return write_response(failure, output, 4)
    return write_response(failure, output, 1)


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


def _cleanup_after_failure(
    directory: Path,
    owner: LiveOwner,
    store: ReservationStore,
    process: subprocess.Popen[bytes] | None,
    generation: str,
) -> OwnedCleanupResult:
    try:
        cleanup = cleanup_owned(
            directory, owner, store=store, expected_generation=generation
        )
    except Exception:
        cleanup = OwnedCleanupResult(False, "failed", "cleanup_unconfirmed")
    if process is not None and not cleanup.ok:
        with suppress(OSError, subprocess.SubprocessError):
            process.poll()
    return cleanup


def _terminate_child(process: subprocess.Popen[bytes]) -> None:
    """Use the still-held child handle when identity persistence itself failed."""
    if process.poll() is None:
        with suppress(OSError, subprocess.SubprocessError):
            process.kill()
            process.wait(timeout=5)


def _failure_response(
    response: dict[str, object], cleanup: OwnedCleanupResult
) -> dict[str, object]:
    error = response.get("error")
    return {
        "ok": False,
        "error": error if isinstance(error, str) else "owned start failed",
        "cleanup": cleanup.to_data(),
    }


def _is_occupied_error(error: object) -> bool:
    """Return true for a daemon error text that reports a foreign or unusable emulator."""
    return isinstance(error, str) and any(
        marker in error
        for marker in (
            "occupied by an unowned emulator",
            "unreadable AVD name",
            "is not online",
        )
    )


def _refusal(reason: str, output: TextIO | None) -> int:
    return write_response({"ok": False, "reason": reason}, output, 4)


def write_response(
    response: dict[str, object], output: TextIO | None, exit_code: int
) -> int:
    """Write one compact JSON reply line and return the exit code."""
    stream = output if output is not None else sys.stdout
    stream.write(json.dumps(response, separators=(",", ":")) + "\n")
    stream.flush()
    return exit_code
