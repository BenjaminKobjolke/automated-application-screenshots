"""Start and stop only the emulator recorded by an owned live-session generation."""

from __future__ import annotations

import subprocess

from screenshot_tool import android_emulator_runtime as emulator_runtime
from screenshot_tool.android_emulator_host import (
    EmulatorLifecycleHost,
    emulator_command,
    finish_start,
    kill_by_adb,
)
from screenshot_tool.emulator_claim import OwnedClaim
from screenshot_tool.emulator_health import SLOW_PACKAGE_MANAGER_SECONDS, package_manager_seconds
from screenshot_tool.emulator_process import launch_emulator
from screenshot_tool.live_recovery_device_identity import port_is_available, select_console_port
from screenshot_tool.live_reservations import AvdReservation
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity


def ensure_owned_emulator(
    host: EmulatorLifecycleHost,
    claim: OwnedClaim,
    avd: str | None,
    headless: bool,
    timeout: float,
    gpu: str | None,
) -> str:
    """Use only the process and serial recorded by this active generation."""
    if avd != claim.avd:
        raise LiveError("owned session AVD does not match its reservation")
    reservation = claim.current()
    states = host.device_states(min(timeout, emulator_runtime.ADB_TIMEOUT_SECONDS))
    target_serial = _recorded_online_serial(host, claim, reservation, states)
    if target_serial is not None:
        host._serial = target_serial
        host._wait_for_boot(target_serial, timeout)
        seconds = package_manager_seconds(host._runner, host.adb_path(), target_serial)
        if seconds >= SLOW_PACKAGE_MANAGER_SECONDS:
            raise LiveError(
                f"owned Android emulator {target_serial} is degraded; refusing to restart it"
            )
        return finish_start(host, target_serial)

    recorded_process = reservation.emulator
    if recorded_process is not None and recorded_process.is_alive_match():
        raise LiveError(
            "owned Android emulator process is alive but its recorded serial is unavailable"
        )
    claim.current()
    port = select_console_port(states, port_is_available)
    command = emulator_command(host, claim.avd, headless, gpu, port=port)
    return _launch_owned(host, claim, command, timeout, set(states))


def _recorded_online_serial(
    host: EmulatorLifecycleHost,
    claim: OwnedClaim,
    reservation: AvdReservation,
    states: dict[str, str],
) -> str | None:
    """Return the recorded online serial of the claimed AVD, refusing any foreign match."""
    target_serial: str | None = None
    for serial, state in states.items():
        serial_avd = _avd_or_empty(host, serial)
        if not serial_avd:
            raise LiveError(
                f"Android emulator {serial} has an unreadable AVD name; refusing owned start"
            )
        if serial_avd != claim.avd:
            continue
        if not _is_recorded_emulator(reservation, serial):
            raise LiveError(f"Android AVD {claim.avd} is occupied by an unowned emulator")
        if state != "device":
            raise LiveError(f"owned Android emulator {serial} is not online")
        target_serial = serial
    return target_serial


def _is_recorded_emulator(reservation: AvdReservation, serial: str) -> bool:
    """Return true when the serial and a live matching process are both recorded."""
    process = reservation.emulator
    if serial != reservation.serial or process is None:
        return False
    return process.is_alive_match()


def _avd_or_empty(host: EmulatorLifecycleHost, serial: str) -> str:
    """Read a serial's AVD name, treating an unreadable name as empty."""
    try:
        return host.avd_name(serial)
    except (OSError, emulator_runtime.LiveError):
        return ""


def _launch_owned(
    host: EmulatorLifecycleHost,
    claim: OwnedClaim,
    command: list[str],
    timeout: float,
    listed: set[str],
) -> str:
    """Launch the claimed AVD and record its process and serial for this generation."""
    output = host._logs.open_emulator_output() if host._logs is not None else subprocess.DEVNULL
    process = launch_emulator(
        host._runner, command, host._launch_environment, stdout=output, stderr=output
    )
    host._process = process
    host._owns_emulator = True
    _record_launched_emulator(host, claim, process.pid)
    claim.current()
    serial = host._wait_for_serial(timeout, ignore=listed)
    claim.record_serial(serial)
    claim.current()
    if host.avd_name(serial) != claim.avd:
        raise LiveError(f"Android emulator {serial} connected with an unexpected AVD name")
    host._serial = serial
    host._wait_for_boot(serial, timeout)
    return finish_start(host, serial)


def _record_launched_emulator(host: EmulatorLifecycleHost, claim: OwnedClaim, pid: int) -> None:
    """Persist the new emulator, or kill it when cleanup fenced the generation meanwhile."""
    try:
        claim.record_emulator(ProcessIdentity.capture(pid, claim.avd))
    except LiveError:
        # Fenced cleanup never saw this process; only the held handle can stop it.
        emulator_runtime.kill_process_tree(pid)
        host._process = None
        host._owns_emulator = False
        raise


def stop_owned_emulator(host: EmulatorLifecycleHost, claim: OwnedClaim) -> None:
    """Stop only a process and serial still matching this generation's evidence."""
    reservation = claim.current()
    identity = reservation.emulator
    serial = reservation.serial
    if identity is None or not identity.is_alive_match():
        return
    if serial is not None:
        if _avd_or_empty(host, serial) != claim.avd:
            raise LiveError(f"recorded serial {serial} no longer belongs to {claim.avd}")
        if not identity.is_alive_match():
            return
        host._remove_reverse()
        kill_by_adb(host, serial)
    if identity.is_alive_match():
        emulator_runtime.kill_process_tree(identity.pid)
    host._process = None
    host._serial = None
    host._owns_emulator = False
