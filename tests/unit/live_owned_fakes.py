"""Shared setup for owned live-session cleanup tests."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.process_tree import ProcessIdentity


def claim_owned(
    folder: Path,
    store: ReservationStore,
    *,
    owner: str = "owner-a",
    generation: str = "generation-a",
    avd: str = "Pixel_9_Demos",
    serial: str | None = None,
    server: ProcessIdentity | None = None,
    emulator: ProcessIdentity | None = None,
) -> None:
    """Reserve an AVD for the owner and write its owner record into the folder."""
    assert store.acquire(avd, owner, generation, folder) is not None
    if any((server, emulator, serial)):
        assert store.update(avd, generation, server=server, emulator=emulator, serial=serial)
    assert OwnedSession(owner, generation, avd, folder).create_owner_record()


def publish_as_registered_server(
    store: ReservationStore, session: SessionFile
) -> Callable[[Path, object], SessionFile]:
    """Stand in for the detached child: record its own server identity, then publish its session."""

    def publish(directory: Path, _process: object) -> SessionFile:
        reservation = next(item for item in store.list() if Path(item.folder) == Path(directory))
        server = ProcessIdentity(session.pid, 1.0, "screenshot_tool.live_detached")
        assert store.update(reservation.avd, reservation.generation, server=server)
        return session

    return publish
