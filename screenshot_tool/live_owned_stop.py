"""Stop the server and emulator processes recorded by an owned reservation."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from enum import Enum

import psutil

from screenshot_tool.android_sdk import find_sdk_program
from screenshot_tool.live_reservations import AvdReservation
from screenshot_tool.process_tree import (
    ProcessHandle,
    ProcessIdentity,
    ProcessObservationKind,
    kill_process_tree,
    observe_process,
)

SHUTDOWN_TIMEOUT_SECONDS = 15.0
_ADB_TIMEOUT_SECONDS = 10.0
_POLL_SECONDS = 0.25


class DeviceObservationKind(str, Enum):
    """Evidence for the serial recorded by an owned reservation."""

    MATCHING = "matching"
    ABSENT = "absent"
    OFFLINE = "offline"
    FOREIGN = "foreign"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class DeviceObservation:
    """Typed ADB evidence; AVD identity is present only for a matching device."""

    kind: DeviceObservationKind
    avd: str | None = None


def stop_reservation_processes(reservation: AvdReservation) -> str | None:
    """Stop the recorded server, emulator and serial; return the first failure reason."""
    return (
        _stop_recorded_serial(reservation)
        or _stop_recorded_process(reservation.server, "server")
        or _stop_recorded_process(reservation.emulator, "emulator")
    )


def _stop_recorded_process(identity: ProcessIdentity | None, resource: str) -> str | None:
    if identity is None:
        return None
    observation = observe_process(identity)
    if observation.kind in (ProcessObservationKind.ABSENT, ProcessObservationKind.REUSED):
        return None
    if observation.kind is ProcessObservationKind.UNREADABLE or observation.process is None:
        return "process_identity_unreadable"
    try:
        kill_process_tree(observation.process)
    except (psutil.AccessDenied, psutil.ZombieProcess):
        return "process_identity_unreadable"
    except (OSError, PermissionError):
        return f"{resource}_kill_failed"
    after = observe_process(identity)
    if after.kind is ProcessObservationKind.UNREADABLE:
        return "process_identity_unreadable"
    if after.kind is ProcessObservationKind.MATCHING:
        return f"{resource}_kill_unconfirmed"
    return None


def _stop_recorded_serial(reservation: AvdReservation) -> str | None:
    if reservation.serial is None or reservation.emulator is None:
        return None
    process_observation = observe_process(reservation.emulator)
    if process_observation.kind in (ProcessObservationKind.ABSENT, ProcessObservationKind.REUSED):
        return None
    if process_observation.kind is ProcessObservationKind.UNREADABLE:
        return "process_identity_unreadable"
    if process_observation.process is None or not _process_names_serial(
        process_observation.process, reservation.avd, reservation.serial
    ):
        return "serial_process_unconfirmed"
    try:
        return _kill_recorded_device(reservation.serial, reservation.avd)
    except (OSError, subprocess.SubprocessError):
        return "emulator_shutdown_unconfirmed"


def _kill_recorded_device(serial: str, avd: str) -> str | None:
    """Kill the serial only while ADB confirms it still runs the recorded AVD."""
    adb = find_sdk_program("adb", "platform-tools", os.environ)
    device = _observe_device(adb, serial, avd)
    if device.kind in (DeviceObservationKind.ABSENT, DeviceObservationKind.FOREIGN):
        return None
    if device.kind is DeviceObservationKind.OFFLINE:
        return "device_offline"
    if device.kind is DeviceObservationKind.UNREADABLE:
        return "device_inventory_unreadable"
    if device.kind is not DeviceObservationKind.MATCHING:
        return "avd_identity_unconfirmed"
    _run_adb([adb, "-s", serial, "emu", "kill"])
    deadline = time.monotonic() + SHUTDOWN_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        current = _observe_device(adb, serial, avd)
        if current.kind in (DeviceObservationKind.ABSENT, DeviceObservationKind.FOREIGN):
            return None
        if current.kind is DeviceObservationKind.UNREADABLE:
            return "device_inventory_unreadable"
        if current.kind is DeviceObservationKind.OFFLINE:
            return "device_offline"
        time.sleep(min(_POLL_SECONDS, max(0.0, deadline - time.monotonic())))
    return "emulator_shutdown_unconfirmed"


def _run_adb(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run one bounded ADB command without exposing command output to the user."""
    return subprocess.run(
        args,
        capture_output=True,
        check=False,
        text=True,
        timeout=_ADB_TIMEOUT_SECONDS,
    )


def _observe_device(adb: str, serial: str, expected_avd: str) -> DeviceObservation:
    """Read and validate the complete ADB inventory before querying a serial."""
    states = _read_device_states(adb)
    if states is None:
        return DeviceObservation(DeviceObservationKind.UNREADABLE)
    state = states.get(serial)
    if state is None:
        return DeviceObservation(DeviceObservationKind.ABSENT)
    if state != "device":
        return DeviceObservation(DeviceObservationKind.OFFLINE)
    avd = _read_avd_name(adb, serial)
    if avd is None:
        return DeviceObservation(DeviceObservationKind.UNREADABLE)
    if avd != expected_avd:
        return DeviceObservation(DeviceObservationKind.FOREIGN, avd)
    return DeviceObservation(DeviceObservationKind.MATCHING, avd)


def _read_device_states(adb: str) -> dict[str, str] | None:
    """Return every serial's ADB state, or None when the inventory is not fully readable."""
    result = _run_adb([adb, "devices"])
    if result.returncode != 0:
        return None
    lines = result.stdout.splitlines()
    if not lines or lines[0].strip() != "List of devices attached":
        return None
    states: dict[str, str] = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        columns = line.split()
        if len(columns) != 2 or columns[1] not in {"device", "offline", "unauthorized"}:
            return None
        if columns[0] in states:
            return None
        states[columns[0]] = columns[1]
    return states


def _read_avd_name(adb: str, serial: str) -> str | None:
    result = _run_adb([adb, "-s", serial, "emu", "avd", "name"])
    if result.returncode != 0:
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return lines[0] if len(lines) == 1 else None


def _process_names_serial(process: ProcessHandle, avd: str, serial: str) -> bool:
    """Require the retained owned process command to name both AVD and serial port."""
    try:
        command = process.cmdline()
    except (OSError, psutil.Error, subprocess.SubprocessError):
        return False
    if "-avd" not in command:
        return False
    avd_index = command.index("-avd")
    if avd_index + 1 >= len(command) or command[avd_index + 1] != avd:
        return False
    expected_serial = f"emulator-{_console_port(command)}"
    return expected_serial == serial


def _console_port(command: list[str]) -> int:
    """Read the launch port, using the Android emulator default when omitted."""
    try:
        port_index = command.index("-port")
    except ValueError:
        return 5554
    if port_index + 1 >= len(command):
        return -1
    try:
        return int(command[port_index + 1])
    except ValueError:
        return -1
