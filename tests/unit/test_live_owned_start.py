"""Focused contract tests for the owned detached-start handshake."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from live_owned_fakes import publish_as_registered_server

from screenshot_tool import live_owned_start
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_ownership import OWNER_ENV, LiveOwner
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.process_tree import ProcessIdentity


def _settings(tmp_path: Path, avd: str | None = "Pixel_9_Demos") -> LiveSettings:
    return LiveSettings(
        target=LiveTarget.ANDROID_EMULATOR,
        port=8766,
        avd=avd,
        project_dir=tmp_path,
        start_timeout=1,
    )


def test_owned_start_claims_before_spawn_and_returns_generation_metadata(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    process = SimpleNamespace(pid=123, stdin=io.BytesIO())
    spawn = MagicMock(spec=live_owned_start.spawn_server, return_value=process)
    monkeypatch.setattr(live_owned_start, "spawn_server", spawn)
    monkeypatch.setattr(
        live_owned_start,
        "await_session_file",
        publish_as_registered_server(store, SessionFile(1234, "secret", 123, 64, 128)),
    )
    monkeypatch.setattr(
        live_owned_start,
        "send_line",
        lambda *_args, **_kwargs: {"ok": True, "device": "emulator-5554"},
    )
    monkeypatch.setattr(
        live_owned_start.ProcessIdentity,
        "capture",
        lambda pid, marker: ProcessIdentity(pid, 1.0, marker),
    )
    output = io.StringIO()

    result = live_owned_start.start_owned(
        folder, _settings(tmp_path), "caller-a", output, store=store
    )

    assert result == 0
    reply = json.loads(output.getvalue())
    reservation = store.held_avd("Pixel_9_Demos")
    assert reply["owner"] == "caller-a"
    assert reply["generation"] == reservation.generation
    assert reply["avd"] == "Pixel_9_Demos"
    assert reservation.state is ReservationState.READY
    assert reservation.ready is True
    assert reservation.server is not None
    assert "secret" not in output.getvalue()
    command = spawn.call_args.args[0]
    assert command[-2:] == ["--generation", reservation.generation]


@pytest.mark.parametrize(
    ("owner", "avd", "reason"),
    [("bad/owner", "Pixel_9_Demos", "invalid_owner"), ("caller-a", None, "avd_required")],
)
def test_owned_start_refusals_do_not_create_session_files(
    monkeypatch, tmp_path, owner, avd, reason
):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    output = io.StringIO()
    monkeypatch.setattr(
        live_owned_start,
        "spawn_server",
        MagicMock(spec=live_owned_start.spawn_server),
    )

    result = live_owned_start.start_owned(folder, _settings(tmp_path, avd), owner, output, store=store)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == reason
    assert not folder.exists()
    assert store.list() == []
    live_owned_start.spawn_server.assert_not_called()


def test_owned_start_refuses_an_existing_session_folder_unchanged(tmp_path):
    folder = tmp_path / "session"
    folder.mkdir()
    marker = folder / "live-session.json"
    marker.write_text("existing", encoding="utf-8")
    store = ReservationStore(tmp_path / "reservations")
    output = io.StringIO()

    result = live_owned_start.start_owned(folder, _settings(tmp_path), "caller-a", output, store=store)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "folder_in_use"
    assert marker.read_text(encoding="utf-8") == "existing"
    assert store.list() == []


def test_owned_start_refuses_a_recovery_sidecar_without_mutating_it(tmp_path):
    folder = tmp_path / "session"
    folder.mkdir()
    sidecar = folder / "live-recovery.json"
    sidecar.write_text("pending recovery", encoding="utf-8")
    before = sidecar.read_bytes()
    store = ReservationStore(tmp_path / "reservations")
    output = io.StringIO()

    result = live_owned_start.start_owned(folder, _settings(tmp_path), "caller-a", output, store=store)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "folder_in_use"
    assert sidecar.read_bytes() == before
    assert store.list() == []


def test_owned_start_failure_runs_generation_cleanup(monkeypatch, tmp_path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    process = SimpleNamespace(pid=123, stdin=io.BytesIO())
    monkeypatch.setattr(
        live_owned_start,
        "spawn_server",
        MagicMock(spec=live_owned_start.spawn_server, return_value=process),
    )
    monkeypatch.setattr(
        live_owned_start,
        "await_session_file",
        lambda *_args: (_ for _ in ()).throw(TimeoutError("startup timed out")),
    )
    monkeypatch.setattr(
        live_owned_start.ProcessIdentity,
        "capture",
        lambda pid, marker: ProcessIdentity(pid, 1.0, marker),
    )
    cleanup = MagicMock(
        spec=live_owned_start.cleanup_owned,
        return_value=live_owned_start.OwnedCleanupResult(True, "stopped", "clean"),
    )
    monkeypatch.setattr(live_owned_start, "cleanup_owned", cleanup)
    output = io.StringIO()

    result = live_owned_start.start_owned(folder, _settings(tmp_path), "caller-a", output, store=store)

    assert result == 1
    response = json.loads(output.getvalue())
    assert response["ok"] is False
    assert response["error"] == "startup timed out"
    assert response["cleanup"]["action"] == "stopped"
    cleanup.assert_called_once()
    assert cleanup.call_args.args[0] == folder.resolve()
    assert cleanup.call_args.args[1] == LiveOwner("caller-a")
    assert cleanup.call_args.kwargs["store"] is store


def test_owned_start_reports_foreign_device_as_refusal_after_safe_cleanup(
    monkeypatch, tmp_path
):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    process = SimpleNamespace(pid=123, stdin=io.BytesIO())
    monkeypatch.setattr(
        live_owned_start,
        "spawn_server",
        MagicMock(spec=live_owned_start.spawn_server, return_value=process),
    )
    monkeypatch.setattr(
        live_owned_start,
        "await_session_file",
        publish_as_registered_server(store, SessionFile(1234, "secret", 123, 64, 128)),
    )
    monkeypatch.setattr(
        live_owned_start,
        "send_line",
        lambda *_args, **_kwargs: {
            "ok": False,
            "error": "Android AVD Pixel_9_Demos is occupied by an unowned emulator",
        },
    )
    monkeypatch.setattr(
        live_owned_start.ProcessIdentity,
        "capture",
        lambda pid, marker: ProcessIdentity(pid, 1.0, marker),
    )
    monkeypatch.setattr(
        live_owned_start,
        "cleanup_owned",
        MagicMock(
            spec=live_owned_start.cleanup_owned,
            return_value=live_owned_start.OwnedCleanupResult(True, "stopped", "clean"),
        ),
    )
    output = io.StringIO()

    result = live_owned_start.start_owned(folder, _settings(tmp_path), "caller-a", output, store=store)

    response = json.loads(output.getvalue())
    assert result == 4
    assert response["reason"] == "occupied"
    assert response["cleanup"]["action"] == "stopped"


def test_owned_start_rejects_an_existing_reservation_without_mutating_it(tmp_path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    held = store.acquire("Pixel_9_Demos", "caller-b", "generation-b", folder)
    assert held is not None
    output = io.StringIO()

    result = live_owned_start.start_owned(folder, _settings(tmp_path), "caller-a", output, store=store)

    assert result == 4
    assert json.loads(output.getvalue())["reason"] == "reserved"
    assert store.held_avd("Pixel_9_Demos") == held
    assert not folder.exists()


def test_owned_mode_is_selected_only_when_owner_environment_is_set(monkeypatch):
    monkeypatch.delenv(OWNER_ENV, raising=False)
    assert live_owned_start.owner_from_environment() is None
    monkeypatch.setenv(OWNER_ENV, "caller-a")
    assert live_owned_start.owner_from_environment().value == "caller-a"


def test_owned_start_retry_replays_existing_attempt_without_launching_again(monkeypatch, tmp_path):
    from screenshot_tool.live_acquisition_types import OwnedStartRequest

    folder = tmp_path / "session"
    folder.mkdir()
    store = ReservationStore(tmp_path / "reservations")
    request = OwnedStartRequest("attempt-1", "app-generation-1", 1, "Pixel_9_Demos")
    from screenshot_tool.live_acquisition_store import AcquisitionStore
    from screenshot_tool.live_acquisition_types import AcquisitionBinding, AcquisitionState
    acquisitions = AcquisitionStore.for_reservations(store)
    binding = AcquisitionBinding.for_folder("caller-a", request, folder)
    with acquisitions.fence(store, "caller-a", request.attempt_id) as attempt:
        record = attempt.begin(binding, "upstream-generation-1")
        attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED)
    spawn = MagicMock(spec=live_owned_start.spawn_server)
    monkeypatch.setattr(live_owned_start, "spawn_server", spawn)
    output = io.StringIO()

    result = live_owned_start.start_owned(folder, _settings(tmp_path), "caller-a", output,
                                          store=store, request=request)

    reply = json.loads(output.getvalue())
    assert result == 4
    assert reply["ok"] is False
    assert reply["acquisition"]["upstream_generation"] == record.upstream_generation
    assert reply["acquisition"]["state"] == "acquired_unresolved"
    spawn.assert_not_called()
