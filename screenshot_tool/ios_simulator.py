"""Find and identify iOS Simulator devices through ``xcrun simctl``.

Selection is exact: a UDID, or a device name that matches exactly one available
simulator. Ambiguous names, unavailable devices and non-iOS runtimes are refused, and
the generic ``booted`` shortcut is never used, so a run cannot drift onto a developer's
personal simulator.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

IOS_RUNTIME_PREFIX = "com.apple.CoreSimulator.SimRuntime.iOS-"
_UDID = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$")
_LIST_TIMEOUT_S = 60.0


class SimulatorError(RuntimeError):
    """A simulator could not be selected or did not respond as required."""


SimctlRun = Callable[[Sequence[str], float], "subprocess.CompletedProcess[str]"]


def run_simctl(args: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Run ``xcrun simctl`` with an argument list (never a shell string)."""
    try:
        return subprocess.run(
            ["xcrun", "simctl", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as error:
        raise SimulatorError("xcrun not found: install Xcode and its command line tools") from error
    except subprocess.TimeoutExpired as error:
        raise SimulatorError(f"simctl {args[0]} timed out after {timeout:.0f}s") from error


@dataclass(frozen=True)
class SimulatorDevice:
    """One simulator as reported by ``simctl list devices --json``."""

    udid: str
    name: str
    runtime: str
    state: str
    is_available: bool
    device_type: str

    @property
    def runtime_version(self) -> str:
        """The iOS version encoded in the runtime id, e.g. ``26.3``."""
        return self.runtime.removeprefix(IOS_RUNTIME_PREFIX).replace("-", ".")

    @property
    def is_booted(self) -> bool:
        """Whether simctl reports the device as booted."""
        return self.state == "Booted"


class SimulatorInventory:
    """Lists simulators and resolves one exact selection."""

    def __init__(self, run: SimctlRun = run_simctl) -> None:
        self._run = run

    @property
    def run(self) -> SimctlRun:
        """The simctl runner, shared with device controls for resolved simulators."""
        return self._run

    def devices(self) -> tuple[SimulatorDevice, ...]:
        """Return every iOS simulator, available or not."""
        result = self._run(["list", "devices", "--json"], _LIST_TIMEOUT_S)
        if result.returncode != 0:
            raise SimulatorError(f"simctl list failed: {result.stderr.strip()}")
        try:
            data = json.loads(result.stdout)
            groups = data["devices"]
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            raise SimulatorError("simctl list returned unreadable JSON") from error
        return tuple(
            SimulatorDevice(
                udid=str(item.get("udid", "")),
                name=str(item.get("name", "")),
                runtime=runtime,
                state=str(item.get("state", "")),
                is_available=bool(item.get("isAvailable", False)),
                device_type=str(item.get("deviceTypeIdentifier", "")),
            )
            for runtime, items in groups.items()
            if runtime.startswith(IOS_RUNTIME_PREFIX) and isinstance(items, list)
            for item in items
            if isinstance(item, dict)
        )

    def resolve(self, selector: str) -> SimulatorDevice:
        """Return the one available iOS simulator a UDID or exact name selects.

        Raises:
            SimulatorError: For ``booted``, unknown, unavailable or ambiguous selections.
        """
        if not selector or selector.strip().lower() == "booted":
            raise SimulatorError("select a simulator by exact UDID or name, never 'booted'")
        devices = self.devices()
        is_udid = bool(_UDID.match(selector.upper()))
        matches = [
            device
            for device in devices
            if (device.udid.upper() == selector.upper() if is_udid else device.name == selector)
        ]
        if not matches:
            raise SimulatorError(f"no iOS simulator matches {selector!r}")
        available = [device for device in matches if device.is_available]
        if not available:
            raise SimulatorError(
                f"simulator {selector!r} is unavailable (missing runtime?); "
                "install the runtime in Xcode > Settings > Components"
            )
        if len(available) > 1:
            listing = ", ".join(f"{d.udid} (iOS {d.runtime_version})" for d in available)
            raise SimulatorError(f"{len(available)} simulators are named {selector!r}: {listing}")
        return available[0]
