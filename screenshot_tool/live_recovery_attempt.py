"""Run one claimed owned-recovery attempt: open or boot the AVD, restore, stop, release."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from screenshot_tool.android_sdk import find_sdk_program
from screenshot_tool.emulator_launch_environment import build_emulator_environment
from screenshot_tool.live_owned_stop import _stop_recorded_process
from screenshot_tool.live_recovery_device import RecoveredDevice, RecoveryDevice
from screenshot_tool.live_recovery_outcome import (
    RecoveryResult,
    failure_reason,
    finish_receipt,
    is_complete,
    is_occupied,
    result,
    save_progress,
    stop_recovered_device,
)
from screenshot_tool.live_recovery_restore import RestorationExecutor
from screenshot_tool.live_recovery_state import RecoveryBinding, RecoveryReadStatus, RecoveryRecord
from screenshot_tool.live_recovery_store import RecoveryStore
from screenshot_tool.live_recovery_types import (
    RECOVERY_ATTEMPT_SECONDS,
    RecoveryAction,
    RecoveryReason,
    RestorationProgress,
    ShutdownFailure,
)
from screenshot_tool.live_reservations import AvdReservation, ReservationStore
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity

DeviceFactory = Callable[..., RecoveryDevice]
RestoreFactory = Callable[..., RestorationExecutor]
Stopper = Callable[[AvdReservation], str | None]


@dataclass(frozen=True)
class RecoveryAttempt:
    """Everything one claimed recovery attempt needs after authority is confirmed."""

    binding: RecoveryBinding
    store: ReservationStore
    recovery_store: RecoveryStore
    current: AvdReservation
    record: RecoveryRecord
    device_factory: DeviceFactory
    restore_factory: RestoreFactory
    stopper: Stopper
    environment: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))


def _failed(
    attempt: RecoveryAttempt, reason: RecoveryReason, progress: RestorationProgress
) -> RecoveryResult:
    attempt.store.fail_recovery(attempt.binding)
    return result(
        reason,
        RecoveryAction.FAILED,
        1,
        binding=attempt.binding,
        progress=progress,
        complete=is_complete(progress),
    )


def run_attempt(attempt: RecoveryAttempt) -> RecoveryResult:
    """Open or boot the AVD, restore pending obligations, then confirm shutdown and release."""
    request = attempt.binding.request
    progress = attempt.record.progress
    device: RecoveredDevice | None = None
    try:
        launch_environment = build_emulator_environment(attempt.environment)
        adb = find_sdk_program("adb", "platform-tools", launch_environment)
        no_obligations = all(
            value is None
            for value in (
                request.restoration.uninstall_package,
                request.restoration.rotation,
                request.restoration.network_enabled,
            )
        )
        complete = is_complete(progress)
        may_skip_boot = no_obligations or (complete and attempt.record.restoration_flushed)
        device_access = _device_access(
            attempt, adb, no_obligations or may_skip_boot, launch_environment
        )
        attempt_started = time.monotonic()
        device = device_access.open(boot_if_missing=not may_skip_boot)
        # Restoration is idempotent: an opened device is rechecked and synced even when
        # saved progress is complete, which is how an unflushed legacy sidecar gets flushed.
        if not no_obligations and device is not None:
            progress = _restore(attempt, adb, device, attempt_started)
            attempt.recovery_store.save_progress(
                attempt.binding, progress, restoration_flushed=True
            )
    except Exception as error:
        return _attempt_failed(attempt, error, device, progress)
    return _finish_attempt(attempt, device, progress)


def _device_access(
    attempt: RecoveryAttempt,
    adb: str,
    no_obligations: bool,
    launch_environment: Mapping[str, str],
) -> RecoveryDevice:
    binding = attempt.binding
    current = attempt.current
    emulator = "" if no_obligations else find_sdk_program("emulator", "emulator", launch_environment)

    def persist_resources(
        *, recovery_emulator: ProcessIdentity | None = None, recovery_serial: str | None = None
    ) -> bool:
        saved = attempt.recovery_store.save_progress(
            binding,
            attempt.record.progress,
            recovery_emulator=recovery_emulator,
            recovery_serial=recovery_serial,
        )
        return saved.status is RecoveryReadStatus.MATCH

    def fence_server() -> None:
        failure = _stop_recorded_process(current.server, "server")
        if failure:
            raise LiveError("owned recovery process identity is unreadable")

    return attempt.device_factory(
        runner=subprocess,
        adb=adb,
        emulator=emulator,
        environment=launch_environment,
        avd=binding.request.avd,
        original_emulator=current.emulator,
        original_serial=current.serial,
        prior_recovery_emulator=attempt.record.recovery_emulator,
        prior_recovery_serial=attempt.record.recovery_serial,
        persist_resources=persist_resources,
        fence_server=fence_server,
    )


def _restore(
    attempt: RecoveryAttempt, adb: str, device: RecoveredDevice, attempt_started: float
) -> RestorationProgress:
    binding = attempt.binding
    executor = attempt.restore_factory(
        runner=subprocess,
        adb=adb,
        device=device,
        request=binding.request,
        progress=attempt.record.progress,
        persist_progress=lambda updated: save_progress(attempt.recovery_store, binding, updated),
        # One attempt budget spans boot and restoration; the shutdown reserve stays intact.
        total_budget=RECOVERY_ATTEMPT_SECONDS - (time.monotonic() - attempt_started),
    )
    return executor.execute()


def _attempt_failed(
    attempt: RecoveryAttempt,
    error: Exception,
    device: RecoveredDevice | None,
    progress: RestorationProgress,
) -> RecoveryResult:
    """Refuse on an unowned occupant; otherwise stop what was opened and keep the claim."""
    if is_occupied(error):
        attempt.store.fail_recovery(attempt.binding)
        return result(
            RecoveryReason.OCCUPIED,
            RecoveryAction.REFUSED,
            4,
            binding=attempt.binding,
            progress=progress,
            complete=is_complete(progress),
        )
    reason = failure_reason(error)
    shutdown = stop_recovered_device(device, attempt.current, attempt.stopper) if device is not None else None
    if shutdown is not None:
        _persist_shutdown_failure(attempt, shutdown)
        reason = RecoveryReason.SHUTDOWN_UNCONFIRMED
    latest = attempt.recovery_store.read()
    progress = latest.record.progress if latest.record is not None else progress
    return _failed(attempt, reason, progress)


def _finish_attempt(
    attempt: RecoveryAttempt, device: RecoveredDevice | None, progress: RestorationProgress
) -> RecoveryResult:
    shutdown = stop_recovered_device(device, attempt.current, attempt.stopper) if device is not None else None
    if shutdown is not None:
        _persist_shutdown_failure(attempt, shutdown)
        return _failed(attempt, RecoveryReason.SHUTDOWN_UNCONFIRMED, progress)
    receipt = attempt.recovery_store.mark_complete(attempt.binding)
    if receipt.status is not RecoveryReadStatus.MATCH or receipt.record is None:
        return _failed(attempt, RecoveryReason.OWNERSHIP_UNVERIFIABLE, progress)
    return finish_receipt(attempt.store, attempt.recovery_store, attempt.binding, receipt.record.progress)


def _persist_shutdown_failure(attempt: RecoveryAttempt, reason: str) -> None:
    try:
        failure = ShutdownFailure(reason)
    except ValueError:
        failure = ShutdownFailure.EMULATOR_SHUTDOWN_UNCONFIRMED
    latest = attempt.recovery_store.read()
    progress = latest.record.progress if latest.record is not None else attempt.record.progress
    attempt.recovery_store.save_progress(
        attempt.binding,
        progress,
        shutdown_failure=failure,
    )
