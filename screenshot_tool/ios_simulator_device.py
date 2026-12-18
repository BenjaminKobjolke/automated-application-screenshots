"""Operations on one selected iOS Simulator: boot, app lifecycle and native capture.

Every call names the device by UDID. Ownership is explicit: ``boot`` reports whether
this invocation booted the device, and only such a device is shut down again.
"""

from __future__ import annotations

import os
import re
import subprocess
import uuid
from collections.abc import Sequence
from pathlib import Path

from PIL import Image

from .ios_simulator import SimctlRun, SimulatorDevice, SimulatorError, run_simctl

_SHORT_TIMEOUT_S = 60.0
_INSTALL_TIMEOUT_S = 300.0
_LAUNCH_PID = re.compile(r":\s*(\d+)\s*$")


class SimulatorDeviceControl:
    """simctl operations scoped to one device's UDID."""

    def __init__(self, device: SimulatorDevice, run: SimctlRun = run_simctl) -> None:
        self.device = device
        self._run = run

    @property
    def udid(self) -> str:
        """The UDID every operation targets."""
        return self.device.udid

    def boot(self, timeout: float) -> bool:
        """Boot the device unless it already runs; wait until it is ready.

        Returns:
            True when this call booted it (the caller owns the shutdown).
        """
        booted_here = False
        if not self.device.is_booted:
            result = self._run(["boot", self.udid], _SHORT_TIMEOUT_S)
            already = "current state: Booted" in result.stderr
            if result.returncode != 0 and not already:
                raise SimulatorError(f"boot of {self.device.name} failed: {result.stderr.strip()}")
            booted_here = not already
        # "-b" would boot a device someone shut down meanwhile, without this call owning it.
        readiness = ["bootstatus", self.udid, "-b"] if booted_here else ["bootstatus", self.udid]
        try:
            self._checked(readiness, timeout, "boot readiness")
        except SimulatorError:
            if booted_here:
                self._run(["shutdown", self.udid], _SHORT_TIMEOUT_S)
            raise
        return booted_here

    def shutdown(self) -> None:
        """Shut the device down (only call for a device this run booted)."""
        self._checked(["shutdown", self.udid], _SHORT_TIMEOUT_S, "shutdown")

    def install(self, app_bundle: Path) -> None:
        """Install a built ``.app`` bundle."""
        self._checked(["install", self.udid, str(app_bundle)], _INSTALL_TIMEOUT_S, "install")

    def uninstall(self, bundle_id: str) -> None:
        """Remove the app and its data container; a missing app is not an error."""
        self._run(["uninstall", self.udid, bundle_id], _SHORT_TIMEOUT_S)

    def launch(self, bundle_id: str, app_args: Sequence[str] = ()) -> int:
        """Launch (restarting any running instance) and return the app's process id."""
        result = self._checked(
            ["launch", "--terminate-running-process", self.udid, bundle_id, *app_args],
            _SHORT_TIMEOUT_S,
            "launch",
        )
        match = _LAUNCH_PID.search(result.stdout.strip())
        if match is None:
            raise SimulatorError(f"launch printed no process id: {result.stdout.strip()!r}")
        return int(match.group(1))

    def terminate(self, bundle_id: str) -> None:
        """Stop the app if it runs; a stopped app is not an error."""
        self._run(["terminate", self.udid, bundle_id], _SHORT_TIMEOUT_S)

    def screenshot(self, target: Path) -> Path:
        """Capture the display to ``target`` atomically, as an opaque RGB PNG.

        The PNG lands in a temporary sibling first and replaces ``target`` only after it
        decodes, so a failed capture never leaves a file that looks like a new success.
        ``--mask=ignored`` keeps the full rectangular display (store screenshots have no
        device corners). simctl writes RGBA; the alpha must be fully opaque and is dropped.
        """
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.partial.png")
        try:
            self._checked(
                ["io", self.udid, "screenshot", "--type=png", "--mask=ignored", str(partial)],
                _SHORT_TIMEOUT_S,
                "screenshot",
            )
            _store_opaque_rgb(partial)
            os.replace(partial, target)
        except (OSError, SyntaxError) as error:
            raise SimulatorError(f"screenshot was not a readable PNG: {error}") from error
        finally:
            partial.unlink(missing_ok=True)
        return target

    def override_status_bar(self, time_text: str) -> None:
        """Show a fixed, clean status bar (time, full battery, full Wi-Fi)."""
        self._checked(
            [
                "status_bar",
                self.udid,
                "override",
                "--time",
                time_text,
                "--batteryState",
                "charged",
                "--batteryLevel",
                "100",
                "--dataNetwork",
                "wifi",
                "--wifiMode",
                "active",
                "--wifiBars",
                "3",
                "--cellularMode",
                "active",
                "--cellularBars",
                "4",
            ],
            _SHORT_TIMEOUT_S,
            "status bar override",
        )

    def clear_status_bar(self) -> None:
        """Remove all status bar overrides."""
        self._checked(["status_bar", self.udid, "clear"], _SHORT_TIMEOUT_S, "status bar clear")

    def appearance(self) -> str:
        """Return ``light``, ``dark`` or what simctl reports otherwise."""
        result = self._checked(["ui", self.udid, "appearance"], _SHORT_TIMEOUT_S, "appearance")
        return result.stdout.strip()

    def set_appearance(self, style: str) -> None:
        """Switch the device to the ``light`` or ``dark`` appearance."""
        if style not in ("light", "dark"):
            raise SimulatorError(f"appearance must be light or dark, got {style!r}")
        self._checked(["ui", self.udid, "appearance", style], _SHORT_TIMEOUT_S, "appearance")

    def _checked(
        self, args: Sequence[str], timeout: float, step: str
    ) -> subprocess.CompletedProcess[str]:
        result = self._run(args, timeout)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise SimulatorError(f"simctl {step} on {self.device.name} failed: {detail}")
        return result


def _store_opaque_rgb(png: Path) -> None:
    """Rewrite ``png`` in place as RGB; refuse any pixel that is not fully opaque."""
    with Image.open(png) as image:
        image.load()
        if image.mode in ("RGBA", "LA") or "transparency" in image.info:
            alpha = image.convert("RGBA").getchannel("A")
            if alpha.getextrema()[0] != 255:
                raise SimulatorError("screenshot is not fully opaque")
        rgb = image.convert("RGB")
    rgb.save(png, format="PNG")
