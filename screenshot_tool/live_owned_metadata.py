"""Attribute one owned generation's folder metadata, then remove it only while unchanged."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from screenshot_tool.live_control import SessionFile, session_bound_to
from screenshot_tool.live_ownership import OWNER_RECORD_NAME, LiveOwner, OwnedSession
from screenshot_tool.live_reservations import AvdReservation
from screenshot_tool.live_session_file import SessionReadKind

REASON_METADATA_UNATTRIBUTABLE = "session_metadata_unattributable"


class MetadataRemovalKind(Enum):
    """Result of proving and removing a generation's folder metadata."""

    REMOVED = "removed"
    ABSENT = "absent"
    UNATTRIBUTABLE = "unattributable"
    CHANGED = "changed"
    REMOVAL_FAILED = "removal_failed"


@dataclass(frozen=True)
class MetadataRemoval:
    """Typed metadata-removal result."""

    kind: MetadataRemovalKind

    @property
    def ok(self) -> bool:
        """True only when no owner marker or session file of the generation remains."""
        return self.kind in {MetadataRemovalKind.REMOVED, MetadataRemovalKind.ABSENT}


def metadata_absent(folder: Path) -> bool:
    """Whether the folder provably holds neither an owner marker nor a session file, valid or not."""
    return (
        not (folder / OWNER_RECORD_NAME).exists()
        and SessionFile.snapshot(folder).kind is SessionReadKind.MISSING
    )


@dataclass(frozen=True)
class OwnedMetadataPin:
    """Owner marker and session snapshot attributed to one generation before it is stopped.

    ``record`` is None when both files were proven missing; ``session`` is None when the
    session file was proven missing.
    """

    folder: Path
    record: OwnedSession | None
    session: SessionFile | None

    def remove(self) -> MetadataRemoval:
        """Remove the session, then the owner marker, each only while it still equals the pin."""
        try:
            return MetadataRemoval(self._remove())
        except OSError:
            return MetadataRemoval(MetadataRemovalKind.REMOVAL_FAILED)

    def _remove(self) -> MetadataRemovalKind:
        if not self._owner_unchanged():
            return MetadataRemovalKind.CHANGED
        # The stopped server may have removed its own session; anything else must equal the pin.
        if SessionFile.snapshot(self.folder).kind is not SessionReadKind.MISSING and (
            self.session is None or not SessionFile.remove_if_matches(self.folder, self.session)
        ):
            return MetadataRemovalKind.CHANGED
        if self.record is None:
            return MetadataRemovalKind.ABSENT
        if not self._owner_unchanged():
            return MetadataRemovalKind.CHANGED
        (self.folder / OWNER_RECORD_NAME).unlink(missing_ok=True)
        return MetadataRemovalKind.REMOVED

    def _owner_unchanged(self) -> bool:
        if self.record is None:
            return not (self.folder / OWNER_RECORD_NAME).exists()
        return OwnedSession.read_owner_record(self.folder) == self.record


def pin_owned_metadata(
    folder: Path, owner: LiveOwner, reservations: Sequence[AvdReservation]
) -> OwnedMetadataPin | None:
    """Pin the folder's metadata to one of the caller's reservations; None when it is not provably theirs."""
    record = OwnedSession.read_owner_record(folder)
    if record is None:
        return OwnedMetadataPin(folder, None, None) if metadata_absent(folder) else None
    reservation = next(
        (
            item
            for item in reservations
            if record.matches(owner=owner.value, generation=item.generation, avd=item.avd, folder=Path(item.folder))
            and item.owner == owner.value
        ),
        None,
    )
    snapshot = SessionFile.snapshot(folder)
    if reservation is None or snapshot.kind is SessionReadKind.INVALID:
        return None
    # A session is ours only through the owner marker, the reservation and its recorded server together.
    if snapshot.session is not None and not session_bound_to(snapshot.session, reservation.server):
        return None
    return OwnedMetadataPin(folder, record, snapshot.session)


def remove_owned_metadata(
    folder: Path, owner: LiveOwner, reservations: Sequence[AvdReservation]
) -> MetadataRemoval:
    """Attribute and remove in one step, for callers whose processes are already stopped."""
    pin = pin_owned_metadata(folder, owner, reservations)
    if pin is None:
        return MetadataRemoval(MetadataRemovalKind.UNATTRIBUTABLE)
    return pin.remove()
