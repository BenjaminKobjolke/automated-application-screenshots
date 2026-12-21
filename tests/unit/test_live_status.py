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
    assert result["capabilities"]["recover_owned"] is True
    assert result["capabilities"]["stop_owned_error_recovery"] is True
    assert result["capabilities"]["adapter_restoration"] is True
    assert result["capabilities"]["owned_start_receipts"] == 1
    assert result["capabilities"]["legacy_owned_retirement"] == 1
    assert result["recovery_schema_version"] == 1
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


def test_status_exposes_recovery_progress_only_to_the_matching_owner(tmp_path, monkeypatch):
    from screenshot_tool.live_recovery_state import RecoveryBinding
    from screenshot_tool.live_recovery_store import RecoveryStore
    from screenshot_tool.live_recovery_types import RecoveryRequest

    folder = tmp_path / "session"
    folder.mkdir()
    owner_record = OwnedSession("caller-a", "generation-a", "Pixel_9_Demos", folder)
    assert owner_record.create_owner_record()
    store = ReservationStore(tmp_path / "reservations")
    assert store.acquire(owner_record.avd, owner_record.owner, owner_record.generation, folder)
    request = RecoveryRequest.model_validate(
        {
            "schema_version": 1,
            "avd": owner_record.avd,
            "restoration": {
                "uninstall_package": "com.example.validation",
                "rotation": None,
                "network_enabled": None,
            },
        }
    )
    assert RecoveryStore(folder).begin(
        RecoveryBinding(
            LiveOwner.parse(owner_record.owner),
            owner_record.generation,
            folder,
            request,
        )
    ).record is not None

    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", "caller-a")
    own_status = owned_status(folder, store=store)
    assert own_status["session"]["recovery"]["restoration"]["uninstall_package"] == "pending"

    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", "caller-b")
    foreign_status = owned_status(folder, store=store)
    assert "recovery" not in foreign_status["session"]
