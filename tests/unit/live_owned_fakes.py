"""Shared setup for owned live-session cleanup tests."""

from __future__ import annotations

from pathlib import Path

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
