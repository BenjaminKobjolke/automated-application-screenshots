"""Device access and time budget tests for one owner-scoped recovery attempt."""

from __future__ import annotations

from pathlib import Path

import pytest

from live_owned_fakes import claim_owned
from owned_recovery_fakes import FakeDevice, FakeRestore, owned_request

from screenshot_tool import live_recovery_attempt
from screenshot_tool.live_owned_recovery import recover_owned
from screenshot_tool.live_ownership import LiveOwner
from screenshot_tool.live_recovery_device import RecoveredDevice
from screenshot_tool.live_recovery_store import RecoveryBinding, RecoveryStore
from screenshot_tool.live_recovery_types import RECOVERY_ATTEMPT_SECONDS, ObligationStatus
from screenshot_tool.live_reservations import ReservationState, ReservationStore

# Every device action is a double; only the SDK program lookup needs a stable answer.
pytestmark = pytest.mark.usefixtures("stub_android_sdk")


def test_all_null_request_checks_for_existing_device_without_boot_or_restore(tmp_path: Path):
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, store)
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False)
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
        owned_request(),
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
    assert store.update("Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False)
    now = [1000.0]
    monkeypatch.setattr(live_recovery_attempt.time, "monotonic", lambda: now[0])
    budgets: list[float] = []

    class SlowBootDevice(FakeDevice):
        def open(self, *, boot_if_missing: bool = True) -> RecoveredDevice | None:
            now[0] += 200.0
            return super().open(boot_if_missing=boot_if_missing)

    class BudgetRestore(FakeRestore):
        def __init__(self, *, total_budget: float, **kwargs):
            budgets.append(total_budget)
            super().__init__(**kwargs)

    result = recover_owned(
        folder,
        "generation-a",
        owned_request(package="com.example.validation"),
        "owner-a",
        store=store,
        device_factory=SlowBootDevice,
        restore_factory=BudgetRestore,
        stopper=lambda _reservation: None,
    )

    assert result.exit_code == 0
    assert budgets == [RECOVERY_ATTEMPT_SECONDS - 200.0]


def test_flushed_complete_retry_does_not_boot_when_device_is_gone(tmp_path: Path):
    folder = tmp_path / "session"
    reservations = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, reservations)
    assert reservations.update(
        "Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False
    )
    binding = RecoveryBinding(
        LiveOwner("owner-a"), "generation-a", folder,
        owned_request(package="com.example.validation"),
    )
    recovery = RecoveryStore(folder)
    initial = recovery.begin(binding).record
    assert initial is not None
    complete = initial.progress.model_copy(update={"uninstall_package": ObligationStatus.DONE})
    saved = recovery.save_progress(binding, complete, restoration_flushed=True)
    assert saved.record is not None
    boot_flags: list[bool] = []

    class AbsentDevice:
        def __init__(self, **_kwargs):
            pass

        def open(self, *, boot_if_missing: bool = True):
            boot_flags.append(boot_if_missing)
            return None

    result = recover_owned(
        folder,
        "generation-a",
        owned_request(package="com.example.validation"),
        "owner-a",
        store=reservations,
        device_factory=AbsentDevice,
        restore_factory=lambda **_kwargs: (_ for _ in ()).throw(AssertionError("restore repeated")),
        stopper=lambda _reservation: (_ for _ in ()).throw(AssertionError("absent device stopped")),
    )

    assert result.exit_code == 0
    assert boot_flags == [False]
    assert result.reply.released is True


def test_complete_unflushed_retry_boots_rechecks_and_flushes(tmp_path: Path, monkeypatch):
    folder = tmp_path / "session"
    reservations = ReservationStore(tmp_path / "reservations")
    claim_owned(folder, reservations)
    assert reservations.update(
        "Pixel_9_Demos", "generation-a", state=ReservationState.ERROR, ready=False
    )
    binding = RecoveryBinding(
        LiveOwner("owner-a"), "generation-a", folder,
        owned_request(package="com.example.validation"),
    )
    recovery = RecoveryStore(folder)
    initial = recovery.begin(binding).record
    assert initial is not None
    complete = initial.progress.model_copy(update={"uninstall_package": ObligationStatus.DONE})
    assert recovery.save_progress(binding, complete).record is not None
    boot_flags: list[bool] = []
    restores: list[bool] = []
    flushed: list[bool | None] = []
    real_save = RecoveryStore.save_progress

    def spy_save(self, *args, **kwargs):
        flushed.append(kwargs.get("restoration_flushed"))
        return real_save(self, *args, **kwargs)

    monkeypatch.setattr(RecoveryStore, "save_progress", spy_save)

    class RecordingDevice(FakeDevice):
        def open(self, *, boot_if_missing: bool = True) -> RecoveredDevice | None:
            boot_flags.append(boot_if_missing)
            return super().open(boot_if_missing=boot_if_missing)

    class RecordingRestore(FakeRestore):
        def execute(self):
            restores.append(True)
            return super().execute()

    result = recover_owned(
        folder,
        "generation-a",
        owned_request(package="com.example.validation"),
        "owner-a",
        store=reservations,
        device_factory=RecordingDevice,
        restore_factory=RecordingRestore,
        stopper=lambda _reservation: None,
    )

    assert result.exit_code == 0
    assert boot_flags == [True]
    assert restores == [True]
    assert True in flushed
