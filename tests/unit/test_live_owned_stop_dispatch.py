"""Selection and response tests for the compatibility stop-owned command."""

from __future__ import annotations

from stop_dispatch_fakes import error_session, request_file

from screenshot_tool import live_owned_stop_dispatch as dispatch
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_recovery_outcome import result as recovery_result
from screenshot_tool.live_recovery_types import (
    RecoveryAction,
    RecoveryReason,
    RecoveryRequest,
)
from screenshot_tool.live_reservations import ReservationState, ReservationStore


def test_explicit_and_environment_generations_must_agree_before_effects(tmp_path, monkeypatch):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    error_session(folder, store)
    reservation = store.reservation_path("Pixel_9_Isolated").read_bytes()
    owner_record = (folder / "live-owner.json").read_bytes()
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_GENERATION", "generation-other")

    result = dispatch.dispatch_owned_stop(
        folder, "owner-a", "generation-a", None, store=store
    )

    assert result.exit_code == 2
    assert result.to_data() == {
        "ok": False,
        "schema_version": 1,
        "action": "failed",
        "reason": "invalid_generation",
    }
    assert store.reservation_path("Pixel_9_Isolated").read_bytes() == reservation
    assert (folder / "live-owner.json").read_bytes() == owner_record


def test_empty_or_malformed_supplied_generation_is_rejected_before_effects(tmp_path, monkeypatch):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    error_session(folder, store)
    reservation = store.reservation_path("Pixel_9_Isolated").read_bytes()
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_GENERATION", "")

    environment_result = dispatch.dispatch_owned_stop(
        folder, "owner-a", None, None, store=store
    )
    explicit_result = dispatch.dispatch_owned_stop(
        folder, "owner-a", "bad generation", None, store=store
    )

    assert environment_result.exit_code == 2
    assert explicit_result.exit_code == 2
    assert environment_result.reason == explicit_result.reason == "invalid_generation"
    assert store.reservation_path("Pixel_9_Isolated").read_bytes() == reservation


def test_matching_error_without_request_keeps_reservation_and_reports_required(tmp_path):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    error_session(folder, store)
    reservation = store.reservation_path("Pixel_9_Isolated").read_bytes()

    result = dispatch.dispatch_owned_stop(
        folder, "owner-a", "generation-a", None, store=store
    )

    assert result.exit_code == 1
    assert result.reason == "restoration_request_required"
    assert store.reservation_path("Pixel_9_Isolated").read_bytes() == reservation
    assert not (folder / "live-recovery.json").exists()


def test_initial_error_recovery_uses_the_explicit_complete_request(tmp_path, monkeypatch):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    error_session(folder, store)
    request_path = request_file(tmp_path / "request.json", all_null=True)
    calls = []

    def recover(*args, **kwargs):
        calls.append((args, kwargs))
        return recovery_result(
            RecoveryReason.OWNED_RESOURCES_CLEANED,
            RecoveryAction.STOPPED,
            0,
        )

    monkeypatch.setattr(dispatch, "recover_owned", recover)

    result = dispatch.dispatch_owned_stop(
        folder, "owner-a", "generation-a", request_path, store=store
    )

    assert result.exit_code == 0
    assert result.to_data() == {
        "ok": True,
        "schema_version": 1,
        "action": "stopped",
        "reason": "owned_resources_cleaned",
    }
    assert len(calls) == 1
    assert calls[0][0][2] == RecoveryRequest.from_json(request_path.read_bytes())
    assert calls[0][0][2].restoration.model_dump() == {
        "uninstall_package": None,
        "rotation": None,
        "network_enabled": None,
    }


def test_supplied_request_cannot_authorize_an_ordinary_active_session(tmp_path, monkeypatch):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    assert store.acquire("Pixel_9_Isolated", "owner-a", "generation-a", folder)
    assert OwnedSession("owner-a", "generation-a", "Pixel_9_Isolated", folder).create_owner_record()
    request_path = request_file(tmp_path / "request.json")
    monkeypatch.setattr(
        dispatch,
        "recover_owned",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("ordinary sessions cannot enter recovery")
        ),
    )

    result = dispatch.dispatch_owned_stop(
        folder, "owner-a", "generation-a", request_path, store=store
    )

    assert result.exit_code == 1
    assert result.reason == "ordinary_session"
    assert store.held_avd("Pixel_9_Isolated").state is ReservationState.STARTING
