"""Owned-start acquisition evidence survives interruption and refuses conflicting replays."""

from __future__ import annotations

import io
import shutil

import pytest
from owned_start_receipt_helpers import AVD, OWNER, REQUEST, make_env, settings_for, start, stored

from screenshot_tool import live_owned_start
from screenshot_tool.live_acquisition_store import AcquisitionStore, read_record
from screenshot_tool.live_acquisition_types import AcquisitionState, OwnedStartRequest


@pytest.fixture
def env(monkeypatch, tmp_path):
    return make_env(monkeypatch, tmp_path)


def test_parent_interruption_leaves_replayable_unresolved_evidence(env, monkeypatch):
    def interrupted(*_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(live_owned_start, "spawn_server", interrupted)

    with pytest.raises(KeyboardInterrupt):
        start(env)
    monkeypatch.setattr(live_owned_start, "spawn_server", env.spawn)
    code, reply = start(env)

    assert stored(env).state is AcquisitionState.ACQUIRED_UNRESOLVED
    assert code == 4 and reply["reason"] == "attempt_already_started"
    env.spawn.assert_not_called()


def test_failed_output_write_keeps_settled_evidence_for_replay(env):
    class BrokenOutput(io.StringIO):
        def write(self, _text):
            raise OSError("stdout closed")

    with pytest.raises(OSError):
        live_owned_start.start_owned(env.folder, settings_for(env.tmp), OWNER, BrokenOutput(), store=env.store, request=REQUEST)

    record = stored(env)
    assert record.state is AcquisitionState.ACQUIRED_UNRESOLVED
    assert record.serial == "emulator-5554"
    assert record.upstream_generation == env.store.held_avd(AVD).generation
    assert env.spawn.call_count == 1


def test_conflicting_request_for_same_attempt_is_refused_without_launch(env):
    start(env)
    changed = OwnedStartRequest(REQUEST.attempt_id, "app-generation-2", 1, AVD)

    code, reply = start(env, request=changed)

    assert code == 4
    assert reply["reason"] == "attempt_binding_conflict"
    assert reply["acquisition"]["recorded"] is False
    assert reply["acquisition"]["upstream_generation"] is None
    assert env.spawn.call_count == 1


def test_other_owner_cannot_reuse_the_attempt_or_the_held_avd(env):
    first_code, first = start(env)

    code, reply = start(env, owner="caller-b")

    assert first_code == 0
    assert code == 4
    assert reply["reason"] == "folder_in_use"
    assert reply["acquisition"]["state"] == "no_acquisition"
    assert reply["acquisition"]["owner"] == "caller-b"
    assert reply["acquisition"]["upstream_generation"] != first["acquisition"]["upstream_generation"]
    assert env.spawn.call_count == 1


def test_replaced_folder_is_refused(env):
    start(env)
    shutil.rmtree(env.folder)
    env.folder.mkdir()
    (env.folder / "placeholder").write_text("x", encoding="utf-8")

    code, reply = start(env)

    assert code == 4
    assert reply["reason"] == "folder_instance_conflict"
    assert env.spawn.call_count == 1


def test_corrupt_record_fails_closed_without_launch(env):
    env.folder.mkdir()
    acquisitions = AcquisitionStore.for_reservations(env.store)
    path = acquisitions.attempt_lock_path(OWNER, REQUEST.attempt_id).with_suffix(".json")
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")

    code, reply = start(env)

    assert code == 4
    assert reply["reason"] == "corrupt_acquisition_record"
    assert reply["acquisition"]["state"] == "unknown"
    env.spawn.assert_not_called()
    with pytest.raises(ValueError):
        read_record(path)
