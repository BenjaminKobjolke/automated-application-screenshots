"""Device access and time budget tests for one owner-scoped recovery attempt."""

from __future__ import annotations

from pathlib import Path

import pytest

from live_owned_fakes import claim_owned
from owned_recovery_fakes import FakeDevice, FakeRestore, owned_request

from screenshot_tool import live_recovery_attempt
from screenshot_tool.live_owned_recovery import recover_owned
from screenshot_tool.live_recovery_device import RecoveredDevice
from screenshot_tool.live_recovery_types import RECOVERY_ATTEMPT_SECONDS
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
