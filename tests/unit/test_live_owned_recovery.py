"""Focused coordination tests for owner-scoped emulator recovery."""

from __future__ import annotations

from pathlib import Path

from live_owned_fakes import claim_owned

from screenshot_tool import live_recovery_attempt
from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_owned_recovery import recover_owned
from screenshot_tool.live_ownership import LiveOwner
from screenshot_tool.live_recovery_device import RecoveredDevice
from screenshot_tool.live_recovery_types import (
    RECOVERY_ATTEMPT_SECONDS,
    ObligationStatus,
    RecoveryRequest,
)
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.process_tree import ProcessIdentity


def _request(*, package: str | None = None) -> RecoveryRequest:
    return RecoveryRequest.model_validate(
        {
            "schema_version": 1,
            "avd": "Pixel_9_Demos",
            "restoration": {
                "uninstall_package": package,
                "rotation": None,
                "network_enabled": None,
            },
        }
    )


class _Device:
    def __init__(self, *, persist_resources, **_kwargs):
        self.persist_resources = persist_resources

    def open(self, *, boot_if_missing: bool = True) -> RecoveredDevice | None:
        if not boot_if_missing:
            return None
        identity = ProcessIdentity(321, 10.0, "Pixel_9_Demos")
        assert self.persist_resources(recovery_emulator=identity, recovery_serial="emulator-5554")
        return RecoveredDevice("emulator-5554", identity, True)


class _Restore:
    def __init__(self, *, progress, persist_progress, **_kwargs):
        self.progress = progress
        self.persist_progress = persist_progress

    def execute(self):
        completed = self.progress.model_copy(
            update={"uninstall_package": ObligationStatus.DONE}
        )
        assert self.persist_progress(completed)
        return completed


def test_recovery_restores_stops_receipts_then_releases_and_is_idempotent(tmp_path: Path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    server = ProcessIdentity(123, 5.0, "owned-server")
    claim_owned(folder, store, server=server)
    assert store.update(
        "Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False
    )
    SessionFile(1234, "private-control-token", server.pid, 5.0).write(folder)
    calls: list[str] = []

    first = recover_owned(
        folder,
        "generation-a",
        _request(package="com.example.validation"),
        "owner-a",
        store=store,
        device_factory=_Device,
        restore_factory=_Restore,
        stopper=lambda _reservation: calls.append("shutdown") or None,
    )

    assert first.exit_code == 0
    assert first.reply.reason.value == "owned_resources_cleaned"
    assert first.reply.restoration_complete is True
    assert first.reply.released is True
    assert calls == ["shutdown"]
    assert store.held_avd("Pixel_9_Demos") is None
    assert not (folder / "live-owner.json").exists()
    assert SessionFile.read(folder) is None
    sidecar = (folder / "live-recovery.json").read_text(encoding="utf-8")
    assert '"completion_receipt":true' in sidecar
    assert "private-control-token" not in sidecar

    retry = recover_owned(
        folder,
        "generation-a",
        _request(package="com.example.validation"),
        "owner-a",
        store=store,
    )

    assert retry.exit_code == 0
    assert retry.reply.reason.value == "already_recovered"
    assert retry.reply.action.value == "noop"
    assert retry.reply.released is True


def test_recovery_refuses_a_replacement_generation_without_device_effects(tmp_path: Path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store, generation="generation-b")
    assert store.update(
        "Pixel_9_Demos", "generation-b", state=ReservationState.ERROR, ready=False
    )
    effects: list[str] = []

    result = recover_owned(
        folder,
        "generation-a",
        _request(),
        "owner-a",
        store=store,
        device_factory=lambda **_kwargs: effects.append("device"),
    )

    assert result.exit_code == 4
    assert result.reply.reason.value == "stale_generation"
    assert effects == []
    assert store.held_avd("Pixel_9_Demos").generation == "generation-b"


def test_recovery_refuses_a_changed_request_after_recovery_is_claimed(tmp_path: Path):
    from screenshot_tool.live_recovery_state import RecoveryBinding
    from screenshot_tool.live_recovery_store import RecoveryStore

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.update(
        "Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False
    )
    original = _request(package="com.example.one")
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
        _request(package="com.example.two"),
        "owner-a",
        store=store,
        device_factory=lambda **_kwargs: (_ for _ in ()).throw(AssertionError("device opened")),
    )

    assert result.exit_code == 4
    assert result.reply.reason.value == "request_mismatch"


def test_retry_finishes_receipted_release_after_owner_marker_was_removed(tmp_path: Path, monkeypatch):
    from screenshot_tool.live_recovery_state import RecoveryBinding
    from screenshot_tool.live_recovery_store import RecoveryStore

    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.update(
        "Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False
    )
    request = _request()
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


def test_all_null_request_checks_for_existing_device_without_boot_or_restore(tmp_path: Path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.update(
        "Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False
    )
    opens: list[bool] = []

    class NoBootDevice:
        def __init__(self, **_kwargs):
            pass

        def open(self, *, boot_if_missing: bool = True):
            opens.append(boot_if_missing)
            assert boot_if_missing is False
            return None

    result = recover_owned(
        folder,
        "generation-a",
        _request(),
        "owner-a",
        store=store,
        device_factory=NoBootDevice,
        restore_factory=lambda **_kwargs: (_ for _ in ()).throw(AssertionError("restoration ran")),
        stopper=lambda _reservation: (_ for _ in ()).throw(AssertionError("no device to stop")),
    )

    assert result.exit_code == 0
    assert opens == [False]
    assert result.reply.restoration_complete is True


def test_restoration_receives_only_the_attempt_budget_left_after_device_access(
    tmp_path: Path, monkeypatch
):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.update(
        "Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False
    )
    now = [1000.0]
    monkeypatch.setattr(live_recovery_attempt.time, "monotonic", lambda: now[0])
    budgets: list[float] = []

    class SlowBootDevice(_Device):
        def open(self, *, boot_if_missing: bool = True) -> RecoveredDevice | None:
            now[0] += 200.0
            return super().open(boot_if_missing=boot_if_missing)

    class BudgetRestore(_Restore):
        def __init__(self, *, total_budget: float, **kwargs):
            budgets.append(total_budget)
            super().__init__(**kwargs)

    result = recover_owned(
        folder,
        "generation-a",
        _request(package="com.example.validation"),
        "owner-a",
        store=store,
        device_factory=SlowBootDevice,
        restore_factory=BudgetRestore,
        stopper=lambda _reservation: None,
    )

    assert result.exit_code == 0
    assert budgets == [RECOVERY_ATTEMPT_SECONDS - 200.0]
