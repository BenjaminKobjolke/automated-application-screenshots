"""Start a detached Android session under an exclusive shared-caller claim."""

from __future__ import annotations

import secrets
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from typing import TextIO

from screenshot_tool.live_acquisition_types import OwnedStartRequest
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_control import SessionGone, send_line, session_bound_to
from screenshot_tool.live_owned_cleanup import cleanup_owned
from screenshot_tool.live_owned_cleanup_result import OwnedCleanupResult
from screenshot_tool.live_owned_server import SERVER_MODULE as _SERVER_MODULE
from screenshot_tool.live_owned_start_reply import write_failure, write_refusal, write_response
from screenshot_tool.live_ownership import (
    REASON_AVD_REQUIRED,
    REASON_FOLDER_IN_USE,
    REASON_INVALID_OWNER,
    REASON_RESERVED,
    LiveOwner,
    OwnedSession,
)
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.live_server_launch import (
    await_session_file,
    send_settings,
    spawn_server,
    terminate_child,
)
from screenshot_tool.process_tree import ProcessIdentity

_SESSION_FILE_NAME = "live-session.json"
_RECOVERY_FILE_NAME = "live-recovery.json"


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
        return write_refusal(REASON_INVALID_OWNER, output)
    if request is not None:
        from screenshot_tool.live_owned_start_receipt import OwnedStartContext, start_with_receipt

        directory = Path(folder).expanduser().resolve()
        context = OwnedStartContext(directory, settings, caller, store or ReservationStore(), request)
        return start_with_receipt(context, output)
    avd = settings.avd
    if settings.target is not LiveTarget.ANDROID_EMULATOR or not avd:
        return write_refusal(REASON_AVD_REQUIRED, output)

    directory = Path(folder).expanduser().resolve()
    if folder_in_use(directory):
        return write_refusal(REASON_FOLDER_IN_USE, output)

    reservations = store or ReservationStore()
    generation = secrets.token_hex(24)
    reservation = reservations.acquire(avd, caller.value, generation, directory)
    if reservation is None:
        return write_refusal(REASON_RESERVED, output)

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
            if not reservations.update(avd, generation, launcher=identity):
                raise SessionGone("generation fenced after server launch")
            send_settings(process, settings)

        session = await_session_file(directory, process)
        registered = reservations.held_avd(avd)
        if registered is None or not session_bound_to(session, registered.server):
            raise SessionGone("published session does not match the registered server")
        response = send_line(
            directory,
            '{"command":"start"}',
            timeout=session.reply_timeout,
            expected_session=session,
        )
        if response.get("ok") is True:
            return _write_ready(reservations, owned, response, output)
        cleanup = _cleanup_after_failure(directory, caller, reservations, process, generation)
        return write_failure(response, cleanup, output)
    except Exception as error:
        if process is not None and identity is None:
            terminate_child(process)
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
        return write_refusal(REASON_FOLDER_IN_USE, output)
    except OSError as error:
        reservations.release(owned.avd, owned.generation)
        return write_response({"ok": False, "error": str(error)}, output, 1)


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
