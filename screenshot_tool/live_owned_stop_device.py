"""Read and classify the ADB device inventory for owned-stop cleanup."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from screenshot_tool.live_recovery_adb import parse_avd_name_reply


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


def observe_device(
    adb: str,
    serial: str,
    expected_avd: str,
    run_adb: Callable[[list[str]], subprocess.CompletedProcess[str]],
) -> DeviceObservation:
    """Read and validate the complete ADB inventory before querying a serial."""
    states = read_device_states(adb, run_adb)
    if states is None:
        return DeviceObservation(DeviceObservationKind.UNREADABLE)
    state = states.get(serial)
    if state is None:
        return DeviceObservation(DeviceObservationKind.ABSENT)
    if state != "device":
        return DeviceObservation(DeviceObservationKind.OFFLINE)
    avd = read_avd_name(run_adb([adb, "-s", serial, "emu", "avd", "name"]))
    if avd is None:
        return DeviceObservation(DeviceObservationKind.UNREADABLE)
    if avd != expected_avd:
        return DeviceObservation(DeviceObservationKind.FOREIGN, avd)
    return DeviceObservation(DeviceObservationKind.MATCHING, avd)


def read_device_states(
    adb: str,
    run_adb: Callable[[list[str]], subprocess.CompletedProcess[str]],
) -> dict[str, str] | None:
    """Return every serial's ADB state, or None when the inventory is not fully readable."""
    result = run_adb([adb, "devices"])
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


def read_avd_name(result: subprocess.CompletedProcess[str]) -> str | None:
    """Parse a successful ADB AVD-name reply, rejecting command failures."""
    if result.returncode != 0:
        return None
    return parse_avd_name_reply(result.stdout)
