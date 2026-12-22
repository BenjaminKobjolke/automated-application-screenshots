"""Stop the server and emulator processes recorded by an owned reservation."""

from __future__ import annotations

import contextlib
import os
import subprocess
import time

import psutil

from screenshot_tool.android_sdk import find_sdk_program
from screenshot_tool.live_owned_stop_device import (
    DeviceObservation,
    DeviceObservationKind,
    observe_device,
    read_avd_name,
    read_device_states,
)
from screenshot_tool.live_recovery_device_identity import avd_processes
from screenshot_tool.live_recovery_prior import launched_survivors
from screenshot_tool.live_recovery_types import ShutdownFailure
from screenshot_tool.live_reservations import AvdReservation
from screenshot_tool.live_types import LiveError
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
_GONE_CONFIRM_SECONDS = 10.0
_PROBE_TIMEOUT_SECONDS = 5.0


def stop_reservation_processes(reservation: AvdReservation) -> ShutdownFailure | None:
    """Stop the recorded server, emulator and serial; return the first failure reason."""
    serial_failure = _stop_recorded_serial(reservation)
    if serial_failure not in (
        None,
        ShutdownFailure.DEVICE_OFFLINE,
        ShutdownFailure.EMULATOR_SHUTDOWN_UNCONFIRMED,
    ):
        return serial_failure
    process_failure = _stop_server_processes(reservation) or _stop_recorded_process(
        reservation.emulator, "emulator"
    )
    if process_failure is not None or reservation.serial is None:
        return process_failure
    # A recorded launcher can exit while its qemu child keeps the serial alive.
    return _stop_survivors_and_confirm(reservation.emulator, reservation.serial, reservation.avd)


def _stop_server_processes(reservation: AvdReservation) -> ShutdownFailure | None:
    """Stop each distinct server and launcher identity once, preserving unreadable evidence."""
    stopped_pids: set[int] = set()
    for identity in (reservation.server, reservation.launcher):
        if identity is None or identity.pid in stopped_pids:
            continue
        stopped_pids.add(identity.pid)
        # Both share the "server" label: it selects the existing ShutdownFailure vocabulary.
        failure = _stop_recorded_process(identity, "server")
        if failure is not None:
            return failure
    return None


def _stop_survivors_and_confirm(
    launcher: ProcessIdentity | None, serial: str, avd: str
) -> ShutdownFailure | None:
    """Kill same-AVD children provably launched by the launcher, then require the serial gone."""
    try:
        survivors = launched_survivors(launcher, avd, avd_processes) if launcher is not None else []
        for identity, process in survivors:
            kill_process_tree(process)
            if observe_process(identity).kind is ProcessObservationKind.MATCHING:
                return ShutdownFailure.EMULATOR_KILL_UNCONFIRMED
        failure = wait_until_serial_gone(
            find_sdk_program("adb", "platform-tools", os.environ), serial, avd, _GONE_CONFIRM_SECONDS
        )
        if failure is not None:
            return failure
    except LiveError:
        return ShutdownFailure.PROCESS_IDENTITY_UNREADABLE
    except (OSError, PermissionError, subprocess.SubprocessError):
        return ShutdownFailure.EMULATOR_KILL_UNCONFIRMED
    return None


def _stop_recorded_process(identity: ProcessIdentity | None, resource: str) -> ShutdownFailure | None:
    if identity is None:
        return None
    observation = observe_process(identity)
    if observation.kind in (ProcessObservationKind.ABSENT, ProcessObservationKind.REUSED):
        return None
    if observation.kind is ProcessObservationKind.UNREADABLE or observation.process is None:
        return ShutdownFailure.PROCESS_IDENTITY_UNREADABLE
    try:
        kill_process_tree(observation.process)
    except (psutil.AccessDenied, psutil.ZombieProcess):
        return ShutdownFailure.PROCESS_IDENTITY_UNREADABLE
    except (OSError, PermissionError):
        return ShutdownFailure(f"{resource}_kill_failed")
    after = observe_process(identity)
    if after.kind is ProcessObservationKind.UNREADABLE:
        return ShutdownFailure.PROCESS_IDENTITY_UNREADABLE
    if after.kind is ProcessObservationKind.MATCHING:
        return ShutdownFailure(f"{resource}_kill_unconfirmed")
    return None


def _stop_recorded_serial(reservation: AvdReservation) -> ShutdownFailure | None:
    if reservation.serial is None or reservation.emulator is None:
        return None
    process_observation = observe_process(reservation.emulator)
    if process_observation.kind in (ProcessObservationKind.ABSENT, ProcessObservationKind.REUSED):
        return None
    if process_observation.kind is ProcessObservationKind.UNREADABLE:
        return ShutdownFailure.PROCESS_IDENTITY_UNREADABLE
    if process_observation.process is None or not _process_names_serial(
        process_observation.process, reservation.avd, reservation.serial
    ):
        return ShutdownFailure.SERIAL_PROCESS_UNCONFIRMED
    try:
        return _kill_recorded_device(reservation.serial, reservation.avd)
    except (OSError, subprocess.SubprocessError):
        return ShutdownFailure.EMULATOR_SHUTDOWN_UNCONFIRMED


def _kill_recorded_device(serial: str, avd: str) -> ShutdownFailure | None:
    """Kill the serial only while ADB confirms it still runs the recorded AVD."""
    adb = find_sdk_program("adb", "platform-tools", os.environ)
    device = _observe_device(adb, serial, avd)
    if device.kind in (DeviceObservationKind.ABSENT, DeviceObservationKind.FOREIGN):
        return None
    if device.kind is DeviceObservationKind.OFFLINE:
        # A matching owned process is checked by the caller before entering here.
        return ShutdownFailure.DEVICE_OFFLINE
    if device.kind is DeviceObservationKind.UNREADABLE:
        return ShutdownFailure.DEVICE_INVENTORY_UNREADABLE
    if device.kind is not DeviceObservationKind.MATCHING:
        return ShutdownFailure.AVD_IDENTITY_UNCONFIRMED
    _run_adb([adb, "-s", serial, "emu", "kill"])
    failure = wait_until_serial_gone(adb, serial, avd, SHUTDOWN_TIMEOUT_SECONDS)
    return None if failure is None else ShutdownFailure.EMULATOR_SHUTDOWN_UNCONFIRMED


def confirm_serial_gone(serial: str, avd: str) -> bool:
    """Require readable evidence that the owned AVD serial is absent or foreign."""
    adb = find_sdk_program("adb", "platform-tools", os.environ)
    deadline = time.monotonic() + _GONE_CONFIRM_SECONDS

    def run_with_remaining_budget(args: list[str]) -> subprocess.CompletedProcess[str]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(args, 0)
        return subprocess.run(
            args,
            capture_output=True,
            check=False,
            text=True,
            timeout=min(_ADB_TIMEOUT_SECONDS, remaining),
        )

    while True:
        try:
            current = observe_device(adb, serial, avd, run_with_remaining_budget)
        except subprocess.TimeoutExpired:
            return False
        if current.kind in (DeviceObservationKind.ABSENT, DeviceObservationKind.FOREIGN):
            return True
        remaining = deadline - time.monotonic()
        if current.kind is DeviceObservationKind.UNREADABLE or remaining <= 0:
            return False
        time.sleep(min(_POLL_SECONDS, remaining))


def wait_until_serial_gone(adb: str, serial: str, avd: str, budget: float) -> ShutdownFailure | None:
    """Poll until readable ADB evidence shows the serial absent or foreign."""
    deadline = time.monotonic() + budget

    def probe(args: list[str]) -> subprocess.CompletedProcess[str]:
        remaining = deadline - time.monotonic()
        return _run_adb(args, timeout=max(0.01, min(_PROBE_TIMEOUT_SECONDS, remaining)))

    last = DeviceObservationKind.UNREADABLE
    while True:
        with contextlib.suppress(subprocess.TimeoutExpired):
            last = observe_device(adb, serial, avd, probe).kind
        if last in (DeviceObservationKind.ABSENT, DeviceObservationKind.FOREIGN):
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(_POLL_SECONDS, remaining))
    if last is DeviceObservationKind.UNREADABLE:
        return ShutdownFailure.DEVICE_INVENTORY_UNREADABLE
    return ShutdownFailure.EMULATOR_SHUTDOWN_UNCONFIRMED


def _run_adb(args: list[str], *, timeout: float = _ADB_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    """Run one bounded ADB command without exposing command output to the user."""
    return subprocess.run(
        args,
        capture_output=True,
        check=False,
        text=True,
        timeout=timeout,
    )


def _observe_device(adb: str, serial: str, expected_avd: str) -> DeviceObservation:
    """Read and validate the complete ADB inventory before querying a serial."""
    return observe_device(adb, serial, expected_avd, _run_adb)


def _read_device_states(adb: str) -> dict[str, str] | None:
    """Return every serial's ADB state, or None when the inventory is not fully readable."""
    return read_device_states(adb, _run_adb)


def _read_avd_name(adb: str, serial: str) -> str | None:
    result = _run_adb([adb, "-s", serial, "emu", "avd", "name"])
    return read_avd_name(result)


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
