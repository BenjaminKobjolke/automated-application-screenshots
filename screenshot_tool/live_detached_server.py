"""Run and shut down the detached live-session control server."""

from __future__ import annotations

import os
import secrets
import sys
from contextlib import suppress
from pathlib import Path

from .emulator_claim import OwnedClaim
from .live_cli import LiveCLI
from .live_config import LiveSettings
from .live_control import ControlServer, SessionFile, SessionGone, send_line
from .live_detached_support import _is_server_process, shot_reply_timeout, start_reply_timeout
from .live_owned_server import register_server
from .live_ownership import OwnedSession
from .live_reservations import ReservationStore
from .live_session import LiveSession
from .live_types import LiveError
from .process_tree import kill_process_tree


def serve(
    folder: str | Path,
    settings: LiveSettings,
    generation: str | None = None,
) -> int:
    """Run the background live session and its authenticated control server."""
    directory = Path(folder)
    claim = None
    owner_record = None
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
    published_session = SessionFile(server.port, token, os.getpid(), timeout, shot_timeout)
    if claim is not None and owner_record is not None:
        register_server(owner_record, claim.store, lambda: published_session.write(directory))
    else:
        published_session.write(directory)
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
        SessionFile.remove_if_matches(directory, published_session)
        server.close()
    return 0


def _stop_or_kill(folder: str | Path, session: SessionFile) -> None:
    with suppress(SessionGone):
        send_line(folder, '{"command":"stop"}')
    if _is_server_process(session.pid):
        kill_process_tree(session.pid)
    SessionFile.remove(folder)
