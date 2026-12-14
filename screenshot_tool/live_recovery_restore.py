"""Restore only the adapter obligations recorded for an owned recovery request."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable, Sequence
from typing import Protocol

from screenshot_tool import android_emulator_runtime
from screenshot_tool.live_recovery_device import RecoveredDevice
from screenshot_tool.live_recovery_types import (
    RECOVERY_ADB_CALL_SECONDS,
    RECOVERY_ATTEMPT_SECONDS,
    RECOVERY_SHUTDOWN_RESERVE_SECONDS,
    ObligationStatus,
    RecoveryRequest,
    RestorationProgress,
)
from screenshot_tool.live_types import LiveError

_ROTATION_NAMESPACE = "system"
_ACCELEROMETER_ROTATION = "accelerometer_rotation"
_USER_ROTATION = "user_rotation"
_AIRPLANE_MODE = "airplane_mode_on"


class RecoveryRunner(Protocol):
    """Subprocess interface used for bounded, argument-array ADB calls."""

    def run(self, args: Sequence[str], **kwargs: object) -> subprocess.CompletedProcess[str]: ...


ProgressWriter = Callable[[RestorationProgress], bool]


class RestorationExecutor:
    """Apply and confirm immutable restoration obligations on one bound device."""

    def __init__(
        self,
        *,
        runner: RecoveryRunner,
        adb: str,
        device: RecoveredDevice,
        request: RecoveryRequest,
        progress: RestorationProgress,
        persist_progress: ProgressWriter,
        total_budget: float = RECOVERY_ATTEMPT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._runner = runner
        self._adb = adb
        self._device = device
        self._request = request
        self._progress = progress
        self._persist_progress = persist_progress
        self._clock = clock
        started = clock()
        usable_budget = max(0.0, total_budget - RECOVERY_SHUTDOWN_RESERVE_SECONDS)
        self._deadline = started + usable_budget

    def execute(self) -> RestorationProgress:
        """Restore each requested item, persist confirmations, then flush device data."""
        try:
            restoration = self._request.restoration
            if restoration.uninstall_package is not None:
                self._restore_package(restoration.uninstall_package)
            if restoration.rotation is not None:
                self._restore_rotation(
                    _ACCELEROMETER_ROTATION,
                    restoration.rotation.accelerometer_rotation,
                )
                self._restore_rotation(
                    _USER_ROTATION,
                    restoration.rotation.user_rotation,
                )
                self._confirm("rotation")
            if restoration.network_enabled is not None:
                self._restore_network(restoration.network_enabled)
            self._run(["shell", "sync"])
            return self._progress
        except Exception as error:
            raise LiveError("recovery restoration failed") from error

    def _restore_package(self, package: str) -> None:
        installed = self._package_is_installed(package)
        if installed:
            self._run(["shell", "pm", "uninstall", package])
            if self._package_is_installed(package):
                raise RuntimeError("package removal was not confirmed")
        self._confirm("uninstall_package")

    def _package_is_installed(self, package: str) -> bool:
        result = self._run(
            ["shell", "cmd", "package", "list", "packages", "--user", "0", package]
        )
        expected = f"package:{package}"
        return any(line.strip() == expected for line in result.stdout.splitlines())

    def _restore_rotation(self, key: str, expected: str) -> None:
        current = self._read_setting(_ROTATION_NAMESPACE, key)
        if expected == "null":
            self._run(["shell", "settings", "delete", _ROTATION_NAMESPACE, key])
        elif current != expected:
            self._run(
                ["shell", "settings", "put", _ROTATION_NAMESPACE, key, expected]
            )
        if self._read_setting(_ROTATION_NAMESPACE, key) != expected:
            raise RuntimeError("rotation setting was not restored")

    def _restore_network(self, network_enabled: bool) -> None:
        expected_airplane_mode = "0" if network_enabled else "1"
        if self._read_setting("global", _AIRPLANE_MODE) != expected_airplane_mode:
            action = "disable" if network_enabled else "enable"
            self._run(["shell", "cmd", "connectivity", "airplane-mode", action])
        if self._read_setting("global", _AIRPLANE_MODE) != expected_airplane_mode:
            raise RuntimeError("network state was not restored")
        self._confirm("network_enabled")

    def _read_setting(self, namespace: str, key: str) -> str:
        result = self._run(["shell", "settings", "get", namespace, key])
        return result.stdout.strip()

    def _confirm(self, obligation: str) -> None:
        if getattr(self._progress, obligation) is ObligationStatus.DONE:
            return
        updated = self._progress.model_copy(update={obligation: ObligationStatus.DONE})
        if not self._persist_progress(updated):
            raise RuntimeError("restoration progress could not be persisted")
        self._progress = updated

    def _run(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        remaining = self._deadline - self._clock()
        if remaining <= 0:
            raise TimeoutError("recovery restoration budget exhausted")
        return android_emulator_runtime.run_adb(
            self._runner,
            [self._adb, "-s", self._device.serial, *command],
            capture_output=True,
            check=True,
            text=True,
            timeout=min(RECOVERY_ADB_CALL_SECONDS, remaining),
        )

