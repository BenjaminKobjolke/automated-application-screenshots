"""Focused coordination tests for owner-scoped emulator recovery."""

from __future__ import annotations

from pathlib import Path

import pytest
from live_owned_fakes import claim_owned
from owned_recovery_fakes import FakeDevice, FakeRestore, owned_request

from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_owned_recovery import recover_owned
from screenshot_tool.live_ownership import LiveOwner
from screenshot_tool.live_recovery_state import RecoveryBinding
from screenshot_tool.live_recovery_store import RecoveryStore
from screenshot_tool.live_recovery_types import ObligationStatus
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.process_tree import ProcessIdentity

# Every device action is a double; only the SDK program lookup needs a stable answer.
pytestmark = pytest.mark.usefixtures("stub_android_sdk")


def test_recovery_restores_stops_receipts_then_releases_and_is_idempotent(
    tmp_path: Path, monkeypatch
):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    server = ProcessIdentity(123, 5.0, "owned-server")
    claim_owned(folder, store, server=server)
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False)
    SessionFile(1234, "private-control-token", server.pid, 5.0).write(folder)
    calls: list[str] = []
    finalize = store.finalize_recovery

    def record_release(*args, **kwargs):
        calls.append("release")
        return finalize(*args, **kwargs)

    monkeypatch.setattr(store, "finalize_recovery", record_release)

    first = recover_owned(
        folder,
        "generation-a",
        owned_request(package="com.example.validation"),
        "owner-a",
        store=store,
        device_factory=FakeDevice,
        restore_factory=FakeRestore,
        stopper=lambda _reservation: calls.append("shutdown") or None,
    )

    assert first.exit_code == 0
    assert first.reply.reason.value == "owned_resources_cleaned"
    assert first.reply.restoration_complete is True
    assert first.reply.released is True
    assert calls == ["shutdown", "release"]
    assert store.held_avd("Pixel_9_Demos") is None
    assert not (folder / "live-owner.json").exists()
    assert SessionFile.read(folder) is None
    sidecar = (folder / "live-recovery.json").read_text(encoding="utf-8")
    assert '"completion_receipt":true' in sidecar
    assert "private-control-token" not in sidecar

    retry = recover_owned(
        folder,
        "generation-a",
        owned_request(package="com.example.validation"),
        "owner-a",
        store=store,
    )

    assert retry.exit_code == 0
    assert retry.reply.reason.value == "already_recovered"
    assert retry.reply.action.value == "noop"
    assert retry.reply.released is True


def test_uncertain_attempt_returns_to_retryable_error_preserving_request_progress_and_identity(
    tmp_path: Path,
):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.ERROR)
    request = owned_request(package="com.example.validation")
    binding = RecoveryBinding(LiveOwner("owner-a"), "generation-a", folder, request)

    class PartlyFailingRestore(FakeRestore):
        def execute(self):
            progress = self.progress.model_copy(update={"uninstall_package": ObligationStatus.DONE})
            assert self.persist_progress(progress)
            raise RuntimeError("restoration did not finish")

    failed = recover_owned(
        folder,
        "generation-a",
        request,
        "owner-a",
        store=store,
        device_factory=FakeDevice,
        restore_factory=PartlyFailingRestore,
        stopper=lambda _reservation: None,
    )

    held = store.held_avd("Pixel_9_Demos")
    saved = RecoveryStore(folder).read().record
    assert failed.exit_code == 1
    assert held is not None
    assert held.state is ReservationState.ERROR
    assert held.ready is False
    assert held.recovery_digest == binding.digest
    assert saved is not None
    assert saved.request == request
    assert saved.request_digest == binding.digest
    assert saved.progress.uninstall_package is ObligationStatus.DONE

    retry = recover_owned(
        folder,
        "generation-a",
        request,
        "owner-a",
        store=store,
        device_factory=FakeDevice,
        restore_factory=FakeRestore,
        stopper=lambda _reservation: None,
    )

    assert retry.exit_code == 0
    assert retry.reply.released is True
    assert store.held_avd("Pixel_9_Demos") is None


def test_recovery_refuses_a_replacement_generation_without_device_effects(tmp_path: Path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, generation="generation-b")
    assert store.update("Pixel_9_Demos", "generation-b", state=ReservationState.ERROR, ready=False)
    effects: list[str] = []

    result = recover_owned(
        folder,
        "generation-a",
        owned_request(),
        "owner-a",
        store=store,
        device_factory=lambda **_kwargs: effects.append("device"),
    )

    assert result.exit_code == 4
    assert result.reply.reason.value == "stale_generation"
    assert effects == []
    assert store.held_avd("Pixel_9_Demos").generation == "generation-b"


def test_recovery_refuses_a_changed_request_after_recovery_is_claimed(tmp_path: Path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False)
    original = owned_request(package="com.example.one")
    binding = RecoveryBinding(
        owner=LiveOwner.parse("owner-a"),
        expected_generation="generation-a",
        folder=folder,
        request=original,
    )
    assert RecoveryStore(folder).begin(binding).status.value == "match"
    assert store.claim_recovery(binding)

    result = recover_owned(
        folder,
        "generation-a",
        owned_request(package="com.example.two"),
        "owner-a",
        store=store,
        device_factory=lambda **_kwargs: (_ for _ in ()).throw(AssertionError("device opened")),
    )

    assert result.exit_code == 4
    assert result.reply.reason.value == "request_mismatch"


def test_retry_finishes_receipted_release_after_owner_marker_was_removed(
    tmp_path: Path, monkeypatch
):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False)
    request = owned_request()
    binding = RecoveryBinding(LiveOwner.parse("owner-a"), "generation-a", folder, request)
    recovery_store = RecoveryStore(folder)
    assert recovery_store.begin(binding).record is not None
    assert store.claim_recovery(binding)
    assert recovery_store.mark_complete(binding).record.completion_receipt
    (folder / "live-owner.json").unlink()

    first_finalize = store.finalize_recovery
    calls = 0

    def fail_once(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return False
        return first_finalize(*args, **kwargs)

    monkeypatch.setattr(store, "finalize_recovery", fail_once)
    first = recover_owned(folder, "generation-a", request, "owner-a", store=store)
    assert first.exit_code == 1
    assert first.reply.reason.value == "shutdown_unconfirmed"
    assert store.held_avd("Pixel_9_Demos") is not None

    retry = recover_owned(folder, "generation-a", request, "owner-a", store=store)

    assert retry.exit_code == 0
    assert retry.reply.reason.value == "owned_resources_cleaned"
    assert store.held_avd("Pixel_9_Demos") is None


def test_recovery_keeps_owner_marker_and_reservation_when_the_session_is_unattributable(tmp_path: Path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, server=ProcessIdentity(123, 5.0, "owned-server"))
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False)
    foreign = SessionFile(1234, "foreign-token", 999, 5.0)
    foreign.write(folder)
    request = owned_request(package="com.example.validation")

    def recover():
        return recover_owned(
            folder, "generation-a", request, "owner-a", store=store,
            device_factory=FakeDevice, restore_factory=FakeRestore, stopper=lambda _reservation: None,
        )

    failed = recover()

    assert failed.exit_code == 1
    assert failed.reply.reason.value == "shutdown_unconfirmed"
    assert failed.reply.released is False
    assert SessionFile.read(folder) == foreign
    assert (folder / "live-owner.json").exists()
    assert store.held_avd("Pixel_9_Demos") is not None

    assert recover().reply.released is False  # the same bound request stays refused, not blessed
    assert SessionFile.read(folder) == foreign

    SessionFile.remove(folder)  # stands in for separately authorized removal of the foreign file
    retry = recover()

    assert retry.exit_code == 0
    assert retry.reply.released is True
    assert store.held_avd("Pixel_9_Demos") is None
    assert not (folder / "live-owner.json").exists()
