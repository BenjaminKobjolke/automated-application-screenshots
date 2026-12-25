"""Strict, bounded ADB queries used while recovering an owned emulator."""

from __future__ import annotations

import subprocess
from typing import Protocol

from screenshot_tool import android_emulator_runtime as emulator_runtime
from screenshot_tool.live_recovery_device_identity import is_emulator_serial
from screenshot_tool.live_types import LiveError

_INVENTORY_STATES = frozenset({"device", "offline", "unauthorized"})

class AdbRunner(Protocol):
    """Runner accepted by the shared finite-timeout ADB wrapper."""

    def run(self, args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]: ...


def read_device_inventory(
    runner: AdbRunner,
    adb: str,
    *,
    timeout: float,
) -> dict[str, str]:
    """Return a fully validated emulator inventory; malformed output is unreadable."""
    result = emulator_runtime.run_adb(
        runner,
        [adb, "devices"],
        capture_output=True,
        check=False,
        text=True,
        timeout=timeout,
    )
    if result.returncode != 0:
        raise LiveError("recovery device inventory is unreadable")
    lines = result.stdout.splitlines()
    if not lines or lines[0].strip() != "List of devices attached":
        raise LiveError("recovery device inventory is unreadable")
    inventory: dict[str, str] = {}
    seen_serials: set[str] = set()
    for line in lines[1:]:
        if not line.strip():
            continue
        columns = line.split()
        if not _is_inventory_row(columns) or columns[0] in seen_serials:
            raise LiveError("recovery device inventory is unreadable")
        seen_serials.add(columns[0])
        if is_emulator_serial(columns[0]):
            inventory[columns[0]] = columns[1]
    return inventory


def _is_inventory_row(columns: list[str]) -> bool:
    """Whether a split `adb devices` line is exactly a serial and a known state."""
    return len(columns) == 2 and columns[1] in _INVENTORY_STATES


def parse_avd_name_reply(stdout: str) -> str | None:
    """Return one AVD name, ignoring adb's optional trailing console acknowledgement."""
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if lines and lines[-1] == "OK":
        lines.pop()
    no_single_name = len(lines) != 1 or lines[0] == "OK" or lines[0].startswith("KO:")
    if no_single_name:
        return None
    return lines[0]


def read_avd_name(runner: AdbRunner, adb: str, serial: str, *, timeout: float) -> str:
    """Read exactly one AVD name for an online serial."""
    result = emulator_runtime.run_adb(
        runner,
        [adb, "-s", serial, "emu", "avd", "name"],
        capture_output=True,
        check=False,
        text=True,
        timeout=timeout,
    )
    name = parse_avd_name_reply(result.stdout)
    if result.returncode != 0 or name is None:
        raise LiveError("recovery AVD identity is unconfirmed")
    return name
