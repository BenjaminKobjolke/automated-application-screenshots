"""Bind an owned reservation to the detached server before publishing its session file."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import psutil

from screenshot_tool.file_lock import file_lock
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import AvdReservation, ReservationStore
from screenshot_tool.process_tree import ProcessIdentity

SERVER_MODULE = "screenshot_tool.live_detached"


def register_server(
    record: OwnedSession, store: ReservationStore, publish: Callable[[], None]
) -> ProcessIdentity:
    """Record this process as the generation's server and publish its session in one fenced step.

    The reservation lock is held across the claim check, the server update and ``publish``, so
    a stop, error, recovery or replacement claim can never land between them.
    """
    server = ProcessIdentity.capture(os.getpid(), SERVER_MODULE)
    path = store.reservation_path(record.avd)
    with file_lock(path.with_suffix(".lock")):
        reservation = store._read(path, record.avd)
        launcher = _claimed_launcher(reservation, record)
        if launcher is None:
            raise RuntimeError("generation fenced before server registration")
        _require_launched_by(server, launcher)
        store._write_atomic(path, replace(reservation, server=server))
        publish()
    return server


def _claimed_launcher(reservation: AvdReservation, record: OwnedSession) -> ProcessIdentity | None:
    """Return the claim's recorded launcher, or None once the claim is fenced or not this record's."""
    claim_stands = (
        reservation.is_active(record.generation)
        and reservation.recovery_digest is None
        and reservation.owner == record.owner
        and Path(reservation.folder) == record.folder
    )
    return reservation.launcher if claim_stands else None


def _require_launched_by(server: ProcessIdentity, launcher: ProcessIdentity) -> None:
    """Accept the launcher itself or its direct child; unreadable or foreign ancestry is refused."""
    if server.pid == launcher.pid:
        if server.create_time != launcher.create_time:
            raise RuntimeError("detached server identity changed during startup")
        return
    try:
        parent = psutil.Process(server.pid).ppid()
        parent_created = psutil.Process(launcher.pid).create_time()
    except (psutil.Error, OSError) as error:
        raise RuntimeError("detached server launcher identity is unreadable") from error
    if parent != launcher.pid or parent_created != launcher.create_time:
        raise RuntimeError("detached server launcher identity is foreign")
