"""Coordinate emulator startup and ownership-aware shutdown."""

from __future__ import annotations

import subprocess

from screenshot_tool import android_emulator_runtime as emulator_runtime
from screenshot_tool.android_emulator_host import (
    EmulatorLifecycleHost,
    emulator_command,
    finish_start,
    kill_by_adb,
)
from screenshot_tool.android_emulator_owned import ensure_owned_emulator, stop_owned_emulator
from screenshot_tool.app_logger import AppLogger
from screenshot_tool.emulator_claim import OwnedClaim
from screenshot_tool.emulator_health import (
    SLOW_PACKAGE_MANAGER_SECONDS,
    package_manager_seconds,
    restart_degraded,
)
from screenshot_tool.emulator_process import launch_emulator
from screenshot_tool.live_types import LiveError

_STAY_ON_SETTING = "stay_on_while_plugged_in"


def ensure_emulator(
    host: EmulatorLifecycleHost,
    avd: str | None,
    headless: bool,
    timeout: float,
    gpu: str | None = None,
) -> str:
    """Reuse an online emulator or launch the requested AVD and await boot."""
    if isinstance(host.claim, OwnedClaim):
        return ensure_owned_emulator(host, host.claim, avd, headless, timeout, gpu)

    states = host.device_states(min(timeout, emulator_runtime.ADB_TIMEOUT_SECONDS))
    existing = emulator_runtime.online_serials(states)
    # Every listed serial, unauthorized ones included, belongs to an emulator we did not launch.
    listed = set(states)
    owned_serial = host._serial
    avd = _select_running_serial(host, avd, existing)
    _stop_unlisted_owned_emulator(host, existing, owned_serial)

    if host._serial is not None:
        serial = host._serial
        _require_reusable(host, serial, avd)
        host._wait_for_boot(serial, timeout)
        seconds = package_manager_seconds(host._runner, host.adb_path(), serial)
        _require_reusable(host, serial, avd)
        if seconds < SLOW_PACKAGE_MANAGER_SECONDS:
            return finish_start(host, serial)
        avd = restart_degraded(
            host._runner,
            host.adb_path(),
            serial,
            avd,
            seconds,
            host.avd_name,
            host.running_serials,
        )
        host._serial = None
        listed.discard(serial)

    if not avd:
        raise ValueError("live.avd is required when no Android emulator is running")
    command = emulator_command(host, avd, headless, gpu)
    output = host._logs.open_emulator_output() if host._logs is not None else subprocess.DEVNULL
    host.claim.require_available(avd)
    host._process = launch_emulator(
        host._runner, command, host._launch_environment, stdout=output, stderr=output
    )
    host._owns_emulator = True
    host._serial = host._wait_for_serial(timeout, ignore=listed)
    host._wait_for_boot(host._serial, timeout)
    return finish_start(host, host._serial)


def _select_running_serial(
    host: EmulatorLifecycleHost, avd: str | None, existing: list[str]
) -> str:
    """Pick a reusable online serial into the host and return the AVD to use."""
    if avd is not None:
        host.claim.require_available(avd)
        host._serial = next(
            (
                serial
                for serial in existing
                if host.avd_name(serial) == avd and host.claim.serial_is_available(avd)
            ),
            None,
        )
        return avd
    host._serial = None
    unreadable_serial: str | None = None
    for serial in existing:
        serial_avd = host.avd_name(serial)
        if serial_avd and host.claim.serial_is_available(serial_avd):
            host._serial = serial
            host.claim.require_available(serial_avd)
            return serial_avd
        if not serial_avd:
            unreadable_serial = serial
    if unreadable_serial is not None:
        raise LiveError(
            f"Android emulator {unreadable_serial} has an unreadable AVD name; refusing reuse"
        )
    if existing:
        raise LiveError("all running Android emulators are reserved by owned sessions")
    raise ValueError("live.avd is required when no Android emulator is running")


def _require_reusable(host: EmulatorLifecycleHost, serial: str, avd: str) -> None:
    """Fail when a running serial's AVD is reserved by an owned session."""
    host.claim.require_available(avd)
    if not host.claim.serial_is_available(avd):
        raise LiveError(f"Android AVD for {serial} is reserved by an owned session")


def _stop_unlisted_owned_emulator(
    host: EmulatorLifecycleHost, existing: list[str], owned_serial: str | None
) -> None:
    """Clear a stale owned process before starting a replacement AVD."""
    process = host._process
    if host._serial is not None:
        return
    if not host._owns_emulator or process is None:
        return
    if owned_serial is None or owned_serial in existing:
        return
    if process.poll() is not None:
        return

    # ADB can lose a still-running owned process; clear it before launching its replacement.
    emulator_runtime.kill_process_tree(process.pid)
    host._process = None
    host._owns_emulator = False


def stop_emulator(host: EmulatorLifecycleHost) -> None:
    """Shut down only a driver-owned emulator and restore reused-device settings."""
    if isinstance(host.claim, OwnedClaim):
        try:
            stop_owned_emulator(host, host.claim)
        finally:
            if host._logs is not None:
                host._logs.close()
        return
    try:
        try:
            host._remove_reverse()
        except emulator_runtime.LiveError as error:
            AppLogger.warning(str(error))
        if not host._owns_emulator:
            if host._has_saved_stay_on and host._serial is not None:
                restore_command = (
                    ["settings", "put", "global", _STAY_ON_SETTING, host._saved_stay_on]
                    if host._saved_stay_on is not None
                    else ["settings", "delete", "global", _STAY_ON_SETTING]
                )
                try:
                    emulator_runtime.run_adb(
                        host._runner,
                        [host.adb_path(), "-s", host._serial, "shell", *restore_command],
                        capture_output=True,
                        check=False,
                        text=True,
                    )
                except emulator_runtime.LiveError as error:
                    AppLogger.warning(str(error))
            host._saved_stay_on = None
            host._has_saved_stay_on = False
            return
        host._saved_stay_on = None
        host._has_saved_stay_on = False
        if host._serial:
            kill_by_adb(host, host._serial)
        if host._process is not None and host._process.poll() is None:
            emulator_runtime.kill_process_tree(host._process.pid)
        host._process = None
        host._serial = None
        host._owns_emulator = False
    finally:
        if host._logs is not None:
            host._logs.close()
