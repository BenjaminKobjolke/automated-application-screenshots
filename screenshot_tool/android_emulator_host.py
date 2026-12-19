"""Emulator driver state shared by lifecycle steps, and the steps both start paths use."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from typing import Any, Protocol

from screenshot_tool import android_emulator_runtime as emulator_runtime
from screenshot_tool.app_logger import AppLogger
from screenshot_tool.emulator_claim import OwnedClaim, RegistryGuard


class CommandRunner(Protocol):
    """Subprocess operations used by the emulator driver."""

    def run(self, args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]: ...

    def Popen(self, args: Sequence[str], **kwargs: Any) -> subprocess.Popen[str]: ...


class EmulatorLifecycleHost(Protocol):
    """Driver state and operations needed by emulator lifecycle coordination."""

    _runner: CommandRunner
    _launch_environment: dict[str, str]
    _process: subprocess.Popen[str] | None
    _serial: str | None
    _owns_emulator: bool
    _saved_stay_on: str | None
    _has_saved_stay_on: bool
    _logs: Any
    claim: OwnedClaim | RegistryGuard

    def device_states(self, timeout: float | None = None) -> dict[str, str]: ...

    def running_serials(self, timeout: float | None = None) -> list[str]: ...

    def avd_name(self, serial: str) -> str: ...

    def adb_path(self) -> str: ...

    def _emulator_path(self) -> str: ...

    def _wait_for_serial(self, timeout: float, ignore: set[str] | None = None) -> str: ...

    def _wait_for_boot(self, serial: str, timeout: float) -> None: ...

    def _keep_awake(self, serial: str) -> None: ...

    def _remove_reverse(self) -> None: ...


class EmulatorCommandHost(Protocol):
    """The executable lookup needed to construct an emulator invocation."""

    def _emulator_path(self) -> str: ...


def emulator_command(
    host: EmulatorCommandHost,
    avd: str,
    headless: bool,
    gpu: str | None,
    *,
    no_snapshot_load: bool = False,
    port: int | None = None,
) -> list[str]:
    """Build the emulator launch command shared by owned and unowned starts."""
    command = [host._emulator_path(), "-avd", avd]
    if port is not None:
        command.extend(["-port", str(port)])
    command.extend(["-gpu", gpu] if gpu is not None else [])
    if headless:
        command.append("-no-window")
    # A pending crash report can block startup on a hidden consent dialog.
    command.extend(["-no-snapshot-save", "-crash-report-mode", "disabled"])
    if no_snapshot_load:
        command.append("-no-snapshot-load")
    return command


def finish_start(host: EmulatorLifecycleHost, serial: str) -> str:
    """Keep a booted emulator awake, start its logcat and return its serial."""
    host._keep_awake(serial)
    if host._logs is not None:
        host._logs.start_logcat(host.adb_path(), serial)
    return serial


def kill_by_adb(host: EmulatorLifecycleHost, serial: str) -> None:
    """Ask the emulator behind a serial to exit, logging ADB failures."""
    try:
        emulator_runtime.run_adb(
            host._runner,
            [host.adb_path(), "-s", serial, "emu", "kill"],
            capture_output=True,
            check=False,
            text=True,
        )
    except emulator_runtime.LiveError as error:
        AppLogger.warning(str(error))
