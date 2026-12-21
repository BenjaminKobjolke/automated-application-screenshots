"""Acquisition evidence returned by the opt-in owned start on every identifiable path."""

from __future__ import annotations

import json

import pytest
from owned_start_receipt_helpers import AVD, OWNER, REQUEST, make_env, start

from screenshot_tool import live_owned_start
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_acquisition_types import AcquisitionBinding
from screenshot_tool.live_owned_cleanup import OwnedCleanupResult
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import ReservationState, ReservationStore


@pytest.fixture
def env(monkeypatch, tmp_path):
    return make_env(monkeypatch, tmp_path)


def _cleanup_that_releases(action="stopped"):
    def cleanup(_folder, _owner, *, store, expected_generation):
        store.release(AVD, expected_generation)
        return OwnedCleanupResult(True, action, "owned_resources_cleaned")

    return cleanup


def test_success_keeps_legacy_fields_and_records_serial(env):
    code, reply = start(env)

    reservation = env.store.held_avd(AVD)
    assert code == 0
    assert reply["ok"] is True
    assert reply["generation"] == reservation.generation == reply["acquisition"]["upstream_generation"]
    assert reply["owner"] == OWNER and reply["avd"] == AVD
    envelope = reply["acquisition"]
    assert envelope["schema_version"] == 1 and envelope["operation"] == "owned_start"
    assert envelope["request"] == REQUEST.to_mapping()
    assert envelope["state"] == "acquired_unresolved"
    assert envelope["serial"] == "emulator-5554"
    assert envelope["folder"]["path"] == str(env.folder.resolve())
    assert reservation.state is ReservationState.READY
    assert "secret" not in json.dumps(reply)


def test_avd_mismatch_is_proven_non_acquisition_before_reservation(env):
    code, reply = start(env, avd="Other_Avd")

    assert code == 4
    assert reply["reason"] == "avd_required"
    assert reply["acquisition"]["state"] == "no_acquisition"
    assert env.store.list() == []
    env.spawn.assert_not_called()


def test_held_reservation_refuses_without_touching_it(env):
    held = env.store.acquire(AVD, "caller-b", "generation-b", env.tmp / "other")

    code, reply = start(env)

    assert code == 4
    assert reply["reason"] == "reserved"
    assert reply["acquisition"]["state"] == "no_acquisition"
    assert env.store.held_avd(AVD) == held
    env.spawn.assert_not_called()


def test_existing_session_folder_is_proven_non_acquisition(env):
    env.folder.mkdir()
    (env.folder / "live-session.json").write_text("existing", encoding="utf-8")

    code, reply = start(env)

    assert code == 4
    assert reply["reason"] == "folder_in_use"
    assert reply["acquisition"]["state"] == "no_acquisition"
    assert env.store.list() == []


def test_lost_owner_record_race_releases_reservation_and_proves_nothing_held(env, monkeypatch):
    monkeypatch.setattr(OwnedSession, "create_owner_record", lambda _self: False)

    code, reply = start(env)

    assert code == 4
    assert reply["reason"] == "folder_in_use"
    assert reply["acquisition"]["state"] == "no_acquisition"
    assert env.store.list() == []


@pytest.mark.parametrize(("released", "state"), [(True, "no_acquisition"), (False, "acquired_unresolved")])
def test_owner_record_write_failure_is_unresolved_unless_release_is_proven(env, monkeypatch, released, state):
    def fail(_self):
        raise OSError("disk full at C:/private/path")

    monkeypatch.setattr(OwnedSession, "create_owner_record", fail)
    if not released:
        monkeypatch.setattr(ReservationStore, "release", lambda *_a: False)

    code, reply = start(env)

    assert code == 1
    assert reply["reason"] == "owner_record_write_failed"
    assert reply["acquisition"]["state"] == state
    assert "private" not in json.dumps(reply)
    env.spawn.assert_not_called()


def test_partial_reservation_write_stays_unresolved_and_never_relaunches(env, monkeypatch):
    def fail(*_args):
        raise OSError("partial write")

    monkeypatch.setattr(ReservationStore, "acquire", fail)

    code, reply = start(env)
    retry_code, retry = start(env)

    assert code == 1
    assert reply["reason"] == "reservation_write_failed"
    assert reply["acquisition"]["state"] == "acquired_unresolved"
    assert retry_code == 4 and retry["reason"] == "attempt_already_started"
    assert retry["acquisition"]["upstream_generation"] == reply["acquisition"]["upstream_generation"]
    env.spawn.assert_not_called()


def test_interrupted_claim_with_reserved_generation_is_reported_not_relaunched(env):
    env.folder.mkdir()
    acquisitions = AcquisitionStore.for_reservations(env.store)
    with acquisitions.fence(env.store, OWNER, REQUEST.attempt_id) as attempt:
        record = attempt.begin(AcquisitionBinding.for_folder(OWNER, REQUEST, env.folder), "upstream-generation-1")
    env.store.acquire(AVD, OWNER, record.upstream_generation, env.folder)

    code, reply = start(env)

    assert code == 4
    assert reply["reason"] == "attempt_already_started"
    assert reply["acquisition"]["state"] == "acquired_unresolved"
    assert reply["acquisition"]["upstream_generation"] == "upstream-generation-1"
    env.spawn.assert_not_called()


def test_failure_before_serial_with_confirmed_release_stays_failed(env, monkeypatch):
    monkeypatch.setattr(
        live_owned_start, "await_session_file", lambda *_a: (_ for _ in ()).throw(TimeoutError("startup timed out"))
    )
    monkeypatch.setattr(live_owned_start, "cleanup_owned", _cleanup_that_releases())

    code, reply = start(env)

    assert code == 1
    assert reply["ok"] is False
    assert reply["error"] == "startup timed out"
    assert reply["cleanup"]["action"] == "stopped"
    envelope = reply["acquisition"]
    assert envelope["state"] == "upstream_released"
    assert envelope["cleanup_scope"] == "upstream"
    assert envelope["serial"] is None
    assert envelope["upstream_generation"]


def test_generic_cleanup_noop_never_proves_release(env, monkeypatch):
    monkeypatch.setattr(live_owned_start, "send_line", lambda *_a, **_k: {"ok": False, "error": "emulator boot failed"})
    monkeypatch.setattr(live_owned_start, "cleanup_owned", _cleanup_that_releases(action="noop"))

    code, reply = start(env)

    assert code == 1
    assert reply["error"] == "emulator boot failed"
    assert reply["acquisition"]["state"] == "acquired_unresolved"
    assert reply["acquisition"]["cleanup_scope"] is None


def test_failed_automatic_cleanup_keeps_primary_error_and_unresolved_state(env, monkeypatch):
    def spawn_fails(*_args):
        raise OSError("server launch failed")

    def cleanup_fails(*_args, **_kwargs):
        raise RuntimeError("cleanup crashed")

    monkeypatch.setattr(live_owned_start, "spawn_server", spawn_fails)
    monkeypatch.setattr(live_owned_start, "cleanup_owned", cleanup_fails)

    code, reply = start(env)

    assert code == 1
    assert reply["ok"] is False
    assert reply["error"] == "server launch failed"
    assert reply["cleanup"]["ok"] is False
    assert reply["acquisition"]["state"] == "acquired_unresolved"
    assert env.store.held_avd(AVD) is not None


def test_cleanup_reporting_stopped_while_reservation_remains_is_not_release(env, monkeypatch):
    monkeypatch.setattr(live_owned_start, "send_line", lambda *_a, **_k: {"ok": False, "error": "response timed out"})
    monkeypatch.setattr(
        live_owned_start, "cleanup_owned", lambda *_a, **_k: OwnedCleanupResult(True, "stopped", "owned_resources_cleaned")
    )

    code, reply = start(env)

    assert code == 1
    assert reply["acquisition"]["state"] == "acquired_unresolved"


def test_generation_fenced_after_server_reply_never_reports_ready(env, monkeypatch):
    def launch(owned, _settings, _caller, reservations, output):
        reservations.release(owned.avd, owned.generation)
        return live_owned_start.write_response({"ok": True, "generation": owned.generation}, output, 0)

    monkeypatch.setattr(live_owned_start, "launch_claimed", launch)

    code, reply = start(env)

    assert code == 1
    assert reply["ok"] is False
    assert reply["reason"] == "generation_fenced"
    assert "generation" not in reply
    assert reply["acquisition"]["state"] == "acquired_unresolved"
