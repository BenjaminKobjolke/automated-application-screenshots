"""Operations on one selected iOS Simulator: boot, app lifecycle and native capture.

Every call names the device by UDID. Ownership is explicit: ``boot`` reports whether
this invocation booted the device, and only such a device is shut down again.
"""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .ios_simulator import SimctlRun, SimulatorDevice, SimulatorError, run_simctl

_SHORT_TIMEOUT_S = 60.0
_INSTALL_TIMEOUT_S = 300.0
_LAUNCH_PID = re.compile(r":\s*(\d+)\s*$")
# Full battery without the charging bolt, full Wi-Fi and cellular bars.
STATUS_BAR_FLAGS = (
    "--batteryState",
    "discharging",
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
)


@dataclass(frozen=True)
class SystemLocale:
    """Simulator-wide language order and region (``AppleLanguages``, ``AppleLocale``)."""

    languages: tuple[str, ...]
    region: str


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

    def override_status_bar(self, time_value: str) -> None:
        """Show a fixed, clean status bar: time (or ISO date and time), full bars, full battery.

        ``time_value`` in ``YYYY-MM-DDTHH:MM:SS.000Z`` form also fixes the date that iPads
        show; it is displayed in the simulator's (the host's) time zone and language.
        """
        self._checked(
            [
                "status_bar",
                self.udid,
                "override",
                "--time",
                time_value,
                *STATUS_BAR_FLAGS,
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

    def app_container(self, bundle_id: str, kind: str = "data") -> Path:
        """Host path of an installed app's ``app`` bundle or ``data`` container."""
        result = self._checked(
            ["get_app_container", self.udid, bundle_id, kind], _SHORT_TIMEOUT_S, "app container"
        )
        return Path(result.stdout.strip())

    def content_size(self) -> str:
        """The Dynamic Type category, e.g. ``large`` (``unknown`` while shut down)."""
        result = self._checked(["ui", self.udid, "content_size"], _SHORT_TIMEOUT_S, "content size")
        return result.stdout.strip()

    def set_content_size(self, category: str) -> None:
        """Set the Dynamic Type category."""
        self._checked(["ui", self.udid, "content_size", category], _SHORT_TIMEOUT_S, "content size")

    def system_locale(self) -> SystemLocale:
        """The simulator-wide languages and region (status bar, system UI)."""
        result = self._checked(
            ["spawn", self.udid, "defaults", "export", "-g", "-"], _SHORT_TIMEOUT_S, "locale read"
        )
        try:
            data = plistlib.loads(result.stdout.encode("utf-8"))
        except (plistlib.InvalidFileException, ValueError) as error:
            raise SimulatorError(f"unreadable global defaults on {self.device.name}") from error
        languages = data.get("AppleLanguages") or []
        return SystemLocale(
            tuple(str(item) for item in languages), str(data.get("AppleLocale", ""))
        )

    def set_system_locale(self, locale: SystemLocale) -> None:
        """Write the simulator-wide languages and region; they apply after a reboot.

        An empty value deletes the key, so a simulator that had none gets none back.
        """
        prefix = ["spawn", self.udid, "defaults"]
        if locale.languages:
            self._checked(
                [*prefix, "write", "-g", "AppleLanguages", "-array", *locale.languages],
                _SHORT_TIMEOUT_S,
                "language write",
            )
        else:
            self._run([*prefix, "delete", "-g", "AppleLanguages"], _SHORT_TIMEOUT_S)
        if locale.region:
            self._checked(
                [*prefix, "write", "-g", "AppleLocale", locale.region],
                _SHORT_TIMEOUT_S,
                "region write",
            )
        else:
            self._run([*prefix, "delete", "-g", "AppleLocale"], _SHORT_TIMEOUT_S)

    def reboot(self, timeout: float) -> None:
        """Shut down and boot again (system locale changes need it); ownership is unchanged.

        Tolerates a device that is already shut down or already booted, so it can also
        repair a half-done earlier reboot.
        """
        result = self._run(["shutdown", self.udid], _SHORT_TIMEOUT_S)
        if result.returncode != 0 and "current state: Shutdown" not in result.stderr:
            raise SimulatorError(
                f"simctl shutdown on {self.device.name} failed: {result.stderr.strip()}"
            )
        self.ensure_booted(timeout)

    def ensure_booted(self, timeout: float) -> None:
        """Boot unless it already runs, and wait until it is ready."""
        result = self._run(["boot", self.udid], _SHORT_TIMEOUT_S)
        if result.returncode != 0 and "current state: Booted" not in result.stderr:
            raise SimulatorError(
                f"simctl boot on {self.device.name} failed: {result.stderr.strip()}"
            )
        self._checked(["bootstatus", self.udid, "-b"], timeout, "boot readiness")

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
