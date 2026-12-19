"""Read an app's own diagnostics log from its simulator data container (host side).

An app (for GoRabbits: its debug-only media fixture) may append lines
``<utc time> <kind> <summary>`` to a file in its data container. The tool reads it
without any protocol change:

* ``fixture-start <revision>`` proves which app build answered the launch;
* ``flutter-error`` / ``uncaught`` mark a framework error (overflow stripes, a red
  error box) that a frame comparison cannot see, so the capture is rejected;
* ``network-refused <target>`` lines are kept as evidence of blocked traffic.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from .ios_simulator_device import SimulatorDeviceControl
from .live_types import LiveError

ERROR_KINDS = ("flutter-error", "uncaught")
_START = "fixture-start"


class AppDiagnostics:
    """Lines of one installed app's diagnostics log, read incrementally."""

    def __init__(
        self,
        control: SimulatorDeviceControl,
        bundle_id: str,
        relative_path: str,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._control = control
        self._bundle_id = bundle_id
        self._relative = relative_path
        self._sleep = sleep
        self._checked = 0

    def require_start(self, revision: str | None, timeout: float = 20.0) -> None:
        """Wait for the start line; refuse another fixture revision or a non-fixture app."""
        deadline = time.monotonic() + timeout
        while True:
            starts = [entry for kind, entry in self._entries() if kind == _START]
            if starts:
                if revision and starts[-1] != revision:
                    raise LiveError(
                        f"the app runs fixture {starts[-1]}, not the profile's {revision}; rebuild it"
                    )
                return
            if time.monotonic() >= deadline:
                raise LiveError(
                    "the launched app wrote no fixture start line; is the fixture build installed?"
                )
            self._sleep(0.5)

    def new_errors(self) -> list[str]:
        """Framework errors logged since the previous call (startup included at first)."""
        entries = self._entries()
        fresh = entries[self._checked :]
        self._checked = len(entries)
        return [f"{kind} {text}" for kind, text in fresh if kind in ERROR_KINDS]

    def network_refusals(self) -> list[str]:
        """Every outbound target the app reported as refused."""
        return [text for kind, text in self._entries() if kind == "network-refused"]

    def _entries(self) -> list[tuple[str, str]]:
        path = self._control.app_container(self._bundle_id, "data") / self._relative
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return []
        except OSError as error:
            raise LiveError(f"cannot read the app's diagnostics: {error}") from error
        entries = []
        for line in lines:
            parts = line.split(" ", 2)
            if len(parts) >= 2:
                entries.append((parts[1], parts[2] if len(parts) == 3 else ""))
        return entries


def diagnostics_path(value: str | None) -> str | None:
    """Validate a profile's container-relative log path (no escaping the container)."""
    if value is None:
        return None
    path = Path(value)
    if not value.strip():
        raise ValueError("app.diagnostics_log must be a relative path inside the data container")
    if path.anchor or ".." in path.parts:
        raise ValueError("app.diagnostics_log must be a relative path inside the data container")
    return value
