"""Credential-free status output for shared live sessions."""

import json

from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_ownership import LiveOwner, OwnedSession
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.live_status import owned_status


def test_status_lists_capabilities_and_hides_session_secrets(tmp_path, monkeypatch):
    folder = tmp_path / "session"
    folder.mkdir()
    SessionFile(12345, "never-print-this-token", 9876, 3.0).write(folder)
    owner = LiveOwner.parse("caller-a")
    session = OwnedSession(owner.value, "opaque-generation", "Pixel_9_Demos", folder)
    assert session.create_owner_record()
    store = ReservationStore(tmp_path / "reservations")
    store.acquire(session.avd, owner.value, session.generation, folder)
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", owner.value)

    result = owned_status(folder, store=store)
    rendered = json.dumps(result)

    assert result["schema_version"] == 1
    assert result["capabilities"]["stop_owned"] is True
    assert result["session"] == {
        "kind": "owned",
        "owner_matches": True,
        "state": "starting",
        "ready": False,
        "generation": session.generation,
        "serial": None,
    }
    assert "never-print-this-token" not in rendered
    assert "12345" not in rendered
    assert "9876" not in rendered


def test_status_only_exposes_generation_when_owner_matches(tmp_path, monkeypatch):
    folder = tmp_path / "session"
    folder.mkdir()
    session = OwnedSession("caller-a", "secret-generation", "Pixel_9_Demos", folder)
    session.create_owner_record()
    store = ReservationStore(tmp_path / "reservations")
    store.acquire(session.avd, session.owner, session.generation, folder)
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", "caller-b")

    result = owned_status(folder, store=store)

    assert result["reservations"][0]["owner_matches"] is False
    assert "generation" not in result["reservations"][0]
    assert "generation" not in result["session"]


def test_status_marks_corrupt_reservation_as_error(tmp_path, monkeypatch):
    store = ReservationStore(tmp_path / "reservations")
    store.directory.mkdir()
    path = store.reservation_path("Pixel_9_Demos")
    path.write_text("{broken", encoding="utf-8")
    monkeypatch.delenv("TICKETS_SHARED_DRIVER_OWNER", raising=False)

    result = owned_status(store=store)

    assert result["reservations"][0]["state"] == ReservationState.ERROR.value
    assert result["reservations"][0]["ready"] is False
