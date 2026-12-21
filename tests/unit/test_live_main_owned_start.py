"""Focused tests for the owned-start request and result modes of the live CLI."""

import json
from argparse import Namespace
from unittest.mock import MagicMock

import pytest
from live_main_helpers import run_main

from screenshot_tool import live_main
from screenshot_tool.live_config import LiveSettings, LiveTarget


def test_owned_start_result_is_config_independent_and_requires_request(monkeypatch):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, "--live-owned-start-result", "session")

    assert error.value.code == 2

    calls = []
    monkeypatch.setattr(live_main, "dispatch_one_shot", lambda args: calls.append(args) or 3)
    monkeypatch.setattr("screenshot_tool.main.config.load_config", lambda *_: pytest.fail("loaded config"))
    monkeypatch.setattr("screenshot_tool.main._idle_guard", lambda: pytest.fail("checked idle"))

    result = run_main(monkeypatch, "--live-owned-start-result", "session", "--owned-start-request", "request.json")

    assert result == 3
    assert len(calls) == 1


def test_owned_start_result_replay_never_claims_start_success(monkeypatch, tmp_path, capsys):
    from screenshot_tool.live_acquisition_store import AcquisitionStore
    from screenshot_tool.live_acquisition_types import AcquisitionBinding, OwnedStartRequest
    from screenshot_tool.live_reservations import ReservationStore

    folder = tmp_path / "session"
    folder.mkdir()
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps({
        "schema_version": 1,
        "attempt_id": "attempt-1",
        "app_generation": "app-generation-1",
        "slot": 1,
        "expected_avd": "Pixel_9_Demos",
    }), encoding="utf-8")
    store = ReservationStore(tmp_path / "reservations")
    request = OwnedStartRequest.from_json(request_path.read_bytes())
    acquisitions = AcquisitionStore.for_reservations(store)
    with acquisitions.fence(store, "owner-a", request.attempt_id) as attempt:
        attempt.begin(AcquisitionBinding.for_folder("owner-a", request, folder), "upstream-generation-1")
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(store.directory))
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", "owner-a")

    result = run_main(monkeypatch, "--live-owned-start-result", str(folder), "--owned-start-request", str(request_path))

    response = json.loads(capsys.readouterr().out)
    assert result == 0
    assert response["ok"] is False
    assert response["reason"] == "attempt_result_replayed"
    assert response["acquisition"]["upstream_generation"] == "upstream-generation-1"
    assert response["acquisition"]["operation"] == "owned_start_result"
    assert response["acquisition"]["state"] == "intent"


def _request_file(tmp_path, **changes):
    data = {"schema_version": 1, "attempt_id": "attempt-1", "app_generation": "app-generation-1",
            "slot": 1, "expected_avd": "Pixel_9_Demos", **changes}
    path = tmp_path / "request.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_owned_start_result_without_record_is_unknown_not_no_acquisition(monkeypatch, tmp_path, capsys):
    folder = tmp_path / "session"
    folder.mkdir()
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", "owner-a")

    result = run_main(monkeypatch, "--live-owned-start-result", str(folder),
                      "--owned-start-request", str(_request_file(tmp_path)))

    response = json.loads(capsys.readouterr().out)
    assert result == 3
    assert response["ok"] is False
    assert response["acquisition"]["state"] == "unknown"
    assert response["acquisition"]["upstream_generation"] is None
    assert not (tmp_path / "reservations" / "acquisitions").exists() or not any(
        (tmp_path / "reservations" / "acquisitions").glob("*.json"))


def test_owned_start_result_refuses_other_request_for_recorded_attempt(monkeypatch, tmp_path, capsys):
    from screenshot_tool.live_acquisition_store import AcquisitionStore
    from screenshot_tool.live_acquisition_types import AcquisitionBinding, OwnedStartRequest
    from screenshot_tool.live_reservations import ReservationStore

    folder = tmp_path / "session"
    folder.mkdir()
    store = ReservationStore(tmp_path / "reservations")
    original = OwnedStartRequest.from_json(_request_file(tmp_path).read_bytes())
    with AcquisitionStore.for_reservations(store).fence(store, "owner-a", "attempt-1") as attempt:
        attempt.begin(AcquisitionBinding.for_folder("owner-a", original, folder), "upstream-generation-1")
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(store.directory))
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", "owner-a")

    result = run_main(monkeypatch, "--live-owned-start-result", str(folder), "--owned-start-request",
                      str(_request_file(tmp_path, app_generation="app-generation-2")))

    response = json.loads(capsys.readouterr().out)
    assert result == 4
    assert response == {"ok": False, "reason": "attempt_binding_conflict"}


@pytest.mark.parametrize(("owner", "request_text", "reason"), [
    (None, None, "invalid_owner"),
    ("owner-a", '{"schema_version":1,"schema_version":1}', "duplicate_request_key"),
    ("owner-a", '{"schema_version":1}', "invalid_request_fields"),
])
def test_owned_start_result_refuses_invalid_owner_and_request(monkeypatch, tmp_path, capsys, owner, request_text, reason):
    path = _request_file(tmp_path)
    if request_text is not None:
        path.write_text(request_text, encoding="utf-8")
    if owner is None:
        monkeypatch.delenv("TICKETS_SHARED_DRIVER_OWNER", raising=False)
    else:
        monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", owner)
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))

    result = run_main(monkeypatch, "--live-owned-start-result", str(tmp_path), "--owned-start-request", str(path))

    assert result == 4
    assert json.loads(capsys.readouterr().out) == {"ok": False, "reason": reason}


@pytest.mark.parametrize("arguments", [
    ("--owned-start-request", "request.json"),
    ("--live-status", "--owned-start-request", "request.json"),
    ("--live-owned-start-result", "session", "--live-status", "--owned-start-request", "request.json"),
])
def test_owned_start_request_requires_a_matching_command(monkeypatch, arguments):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, *arguments)

    assert error.value.code == 2


def test_run_live_forwards_a_validated_owned_start_request(monkeypatch, tmp_path):
    from screenshot_tool import live_detached

    start = MagicMock(spec=live_detached.start, return_value=0)
    monkeypatch.setattr(live_detached, "start", start)
    settings = LiveSettings(target=LiveTarget.ANDROID_EMULATOR, port=8766, project_dir=tmp_path)
    args = Namespace(live_start="session", owned_start_request=str(_request_file(tmp_path)))

    assert live_main.run_live(args, settings) == 0

    request = start.call_args.kwargs["owned_request"]
    assert request.attempt_id == "attempt-1"
    assert request.expected_avd == "Pixel_9_Demos"


def test_run_live_refuses_an_invalid_request_before_starting(monkeypatch, tmp_path, capsys):
    from screenshot_tool import live_detached

    start = MagicMock(spec=live_detached.start)
    monkeypatch.setattr(live_detached, "start", start)
    settings = LiveSettings(target=LiveTarget.ANDROID_EMULATOR, port=8766, project_dir=tmp_path)
    args = Namespace(live_start="session", owned_start_request=str(_request_file(tmp_path, slot=0)))

    assert live_main.run_live(args, settings) == 4

    assert json.loads(capsys.readouterr().out) == {"ok": False, "reason": "invalid_request_value"}
    start.assert_not_called()


