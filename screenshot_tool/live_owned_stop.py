"""Stop the server and emulator processes recorded by an owned reservation."""

from __future__ import annotations

import os
import subprocess
import time

from screenshot_tool.android_sdk import find_sdk_program
from screenshot_tool.live_reservations import AvdReservation
from screenshot_tool.process_tree import ProcessIdentity, kill_process_tree

SHUTDOWN_TIMEOUT_SECONDS = 15.0
_ADB_TIMEOUT_SECONDS = 10.0
_POLL_SECONDS = 0.25


def stop_reservation_processes(reservation: AvdReservation) -> str | None:
    """Stop the recorded server, emulator and serial; return the first failure reason."""
    return (
        _stop_recorded_process(reservation.server, "server")
        or _stop_recorded_process(reservation.emulator, "emulator")
        or _stop_recorded_serial(reservation)
    )


def _stop_recorded_process(identity: ProcessIdentity | None, resource: str) -> str | None:
    if identity is None or not identity.is_alive_match():
        return None
    try:
        kill_process_tree(identity.pid)
    except (OSError, PermissionError):
        return f"{resource}_kill_failed"
    if identity.is_alive_match():
        return f"{resource}_kill_unconfirmed"
    return None


def _stop_recorded_serial(reservation: AvdReservation) -> str | None:
    if reservation.serial is None:
        return None
    try:
        adb = find_sdk_program("adb", "platform-tools", os.environ)
        avd = _run_adb([adb, "-s", reservation.serial, "emu", "avd", "name"])
        if avd.returncode != 0:
            return "avd_identity_unconfirmed"
        if (
            next((line.strip() for line in avd.stdout.splitlines() if line.strip()), "")
            != reservation.avd
        ):
            return None
        _run_adb([adb, "-s", reservation.serial, "emu", "kill"])
        deadline = time.monotonic() + SHUTDOWN_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if not _serial_is_listed(adb, reservation.serial):
                return None
            time.sleep(min(_POLL_SECONDS, max(0.0, deadline - time.monotonic())))
        return "emulator_shutdown_unconfirmed"
    except (OSError, subprocess.SubprocessError):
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


def _serial_is_listed(adb: str, serial: str) -> bool:
    result = _run_adb([adb, "devices"])
    if result.returncode != 0:
        raise OSError("adb could not confirm emulator shutdown")
    return any(
        columns and columns[0] == serial
        for columns in (line.split() for line in result.stdout.splitlines()[1:])
    )
