"""Attribution and guarded removal of one owned generation's folder metadata."""

from __future__ import annotations

from pathlib import Path

import pytest
from live_owned_fakes import claim_owned

from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_owned_metadata import (
    MetadataRemovalKind,
    metadata_absent,
    pin_owned_metadata,
    remove_owned_metadata,
)
from screenshot_tool.live_ownership import OWNER_RECORD_NAME, LiveOwner
from screenshot_tool.live_reservations import AvdReservation, ReservationStore
from screenshot_tool.live_session_file import SessionReadKind
from screenshot_tool.process_tree import ProcessIdentity

OWNER = LiveOwner("owner-a")
AVD = "Pixel_9_Demos"
SERVER = ProcessIdentity(123, 10.0, "owned-server")
SESSION = SessionFile(1234, "owned-token", SERVER.pid, 5.0)


def owned(tmp_path: Path, *, server: ProcessIdentity | None = SERVER) -> tuple[Path, list[AvdReservation]]:
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, server=server)
    held = store.held_avd(AVD)
    assert held is not None
    return folder, [held]


def test_session_snapshot_tells_missing_from_malformed(tmp_path: Path) -> None:
    assert SessionFile.snapshot(tmp_path).kind is SessionReadKind.MISSING
    (tmp_path / "live-session.json").write_text("{not json", encoding="utf-8")
    assert SessionFile.snapshot(tmp_path).kind is SessionReadKind.INVALID
    assert SessionFile.read(tmp_path) is None
    SESSION.write(tmp_path)
    snapshot = SessionFile.snapshot(tmp_path)
    assert (snapshot.kind, snapshot.session) == (SessionReadKind.VALID, SESSION)


def test_attributable_session_and_owner_marker_are_removed(tmp_path: Path) -> None:
    folder, reservations = owned(tmp_path)
    SESSION.write(folder)

    assert remove_owned_metadata(folder, OWNER, reservations).kind is MetadataRemovalKind.REMOVED
    assert metadata_absent(folder)


def test_missing_files_are_absent_and_a_lone_owner_marker_is_removed(tmp_path: Path) -> None:
    folder, reservations = owned(tmp_path)

    assert remove_owned_metadata(folder, OWNER, reservations).kind is MetadataRemovalKind.REMOVED
    assert remove_owned_metadata(folder, OWNER, reservations).kind is MetadataRemovalKind.ABSENT


@pytest.mark.parametrize("session_text", ["{not json", '{"port":1,"token":"t","pid":999,"reply_timeout":5.0}'])
def test_corrupt_or_foreign_session_is_unattributable_and_untouched(tmp_path: Path, session_text: str) -> None:
    folder, reservations = owned(tmp_path)
    session_path = folder / "live-session.json"
    session_path.write_text(session_text, encoding="utf-8")

    assert pin_owned_metadata(folder, OWNER, reservations) is None
    assert remove_owned_metadata(folder, OWNER, reservations).kind is MetadataRemovalKind.UNATTRIBUTABLE
    assert session_path.read_text(encoding="utf-8") == session_text
    assert (folder / OWNER_RECORD_NAME).exists()


def test_session_without_a_recorded_server_is_unattributable(tmp_path: Path) -> None:
    folder, reservations = owned(tmp_path, server=None)
    SESSION.write(folder)

    assert pin_owned_metadata(folder, OWNER, reservations) is None


def test_corrupt_owner_marker_is_not_treated_as_missing(tmp_path: Path) -> None:
    folder, reservations = owned(tmp_path)
    (folder / OWNER_RECORD_NAME).write_text("{not json", encoding="utf-8")

    assert not metadata_absent(folder)
    assert remove_owned_metadata(folder, OWNER, reservations).kind is MetadataRemovalKind.UNATTRIBUTABLE
    assert (folder / OWNER_RECORD_NAME).exists()


def test_other_owner_generation_or_folder_is_unattributable(tmp_path: Path) -> None:
    folder, reservations = owned(tmp_path)
    SESSION.write(folder)
    held = reservations[0]
    elsewhere = AvdReservation(held.owner, held.generation, held.avd, str(tmp_path / "other"), server=SERVER)
    newer = AvdReservation(held.owner, "generation-b", held.avd, held.folder, server=SERVER)

    assert pin_owned_metadata(folder, LiveOwner("owner-b"), reservations) is None
    assert pin_owned_metadata(folder, OWNER, [elsewhere]) is None
    assert pin_owned_metadata(folder, OWNER, [newer]) is None
    assert SessionFile.read(folder) == SESSION


def test_session_replaced_after_the_pin_is_preserved_with_the_owner_marker(tmp_path: Path) -> None:
    folder, reservations = owned(tmp_path)
    SESSION.write(folder)
    pin = pin_owned_metadata(folder, OWNER, reservations)
    assert pin is not None
    replacement = SessionFile(1235, "replacement-token", 456, 5.0)
    replacement.write(folder)

    assert pin.remove().kind is MetadataRemovalKind.CHANGED
    assert SessionFile.read(folder) == replacement
    assert (folder / OWNER_RECORD_NAME).exists()


def test_session_appearing_after_an_empty_pin_is_preserved(tmp_path: Path) -> None:
    folder, reservations = owned(tmp_path)
    pin = pin_owned_metadata(folder, OWNER, reservations)
    assert pin is not None
    SESSION.write(folder)

    assert pin.remove().kind is MetadataRemovalKind.CHANGED
    assert SessionFile.read(folder) == SESSION
    assert (folder / OWNER_RECORD_NAME).exists()


def test_session_the_server_removed_itself_still_releases_the_owner_marker(tmp_path: Path) -> None:
    folder, reservations = owned(tmp_path)
    SESSION.write(folder)
    pin = pin_owned_metadata(folder, OWNER, reservations)
    assert pin is not None
    SessionFile.remove(folder)

    assert pin.remove().kind is MetadataRemovalKind.REMOVED
    assert metadata_absent(folder)


def test_failed_session_unlink_keeps_the_owner_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, reservations = owned(tmp_path)
    SESSION.write(folder)

    def locked(*_args: object, **_kwargs: object) -> bool:
        raise PermissionError("session file is locked")

    monkeypatch.setattr(SessionFile, "remove_if_matches", staticmethod(locked))

    assert remove_owned_metadata(folder, OWNER, reservations).kind is MetadataRemovalKind.REMOVAL_FAILED
    assert SessionFile.read(folder) == SESSION
    assert (folder / OWNER_RECORD_NAME).exists()
