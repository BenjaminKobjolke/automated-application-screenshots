"""Validate environment ownership before detached-session control operations."""

from __future__ import annotations

from pathlib import Path

from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_ownership import (
    REASON_INVALID_OWNER,
    REASON_NOT_OWNED_SESSION,
    REASON_NOT_OWNER,
    REASON_STALE_GENERATION,
    LiveOwner,
    OwnedSession,
)
from screenshot_tool.live_reservations import ReservationStore

_RECOVERY_FILE_NAME = "live-recovery.json"


def owned_access(
    folder: str | Path,
) -> tuple[LiveOwner | None, OwnedSession | None, str | None]:
    """Return the caller and record only when their generation still holds."""
    try:
        owner = LiveOwner.from_environment()
    except ValueError:
        return None, None, REASON_INVALID_OWNER
    directory = Path(folder).expanduser().resolve()
    if (directory / _RECOVERY_FILE_NAME).exists():
        return owner, None, REASON_NOT_OWNER
    record_path = directory / "live-owner.json"
    record = OwnedSession.read_owner_record(directory)
    if record is None:
        if record_path.exists():
            return owner, None, REASON_NOT_OWNER
        if owner is not None and SessionFile.read(directory) is not None:
            return owner, None, REASON_NOT_OWNED_SESSION
        return owner, None, None
    if owner is None or record.owner != owner.value:
        return owner, record, REASON_NOT_OWNER
    reservation = ReservationStore().held_avd(record.avd)
    if reservation is None or reservation.generation != record.generation:
        return owner, record, REASON_STALE_GENERATION
    return owner, record, None
