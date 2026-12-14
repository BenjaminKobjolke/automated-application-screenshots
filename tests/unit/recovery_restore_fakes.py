"""Fake ADB runners and builders shared by the recovery restoration executor tests."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from typing import Any

from screenshot_tool import live_recovery_restore
from screenshot_tool.live_recovery_device import RecoveredDevice
from screenshot_tool.live_recovery_types import (
    ObligationStatus,
    RecoveryRequest,
    RestorationProgress,
)
from screenshot_tool.process_tree import ProcessIdentity


def restore_request(
    *,
    package: str | None = "com.example.validation",
    rotation: dict[str, str] | None = None,
    network: bool | None = True,
) -> RecoveryRequest:
    if rotation is None:
        rotation = {"accelerometer_rotation": "1", "user_rotation": "2"}
    return RecoveryRequest.model_validate(
        {
            "schema_version": 1,
            "avd": "Pixel_9_Isolated",
            "restoration": {
                "uninstall_package": package,
                "rotation": rotation,
                "network_enabled": network,
            },
        }
    )


def recovered_device() -> RecoveredDevice:
    return RecoveredDevice(
        serial="emulator-5554",
        emulator=ProcessIdentity(100, 1.0, "Pixel_9_Isolated"),
        launched=False,
    )


def initial_progress(request: RecoveryRequest) -> RestorationProgress:
    restoration = request.restoration
    return RestorationProgress(
        uninstall_package=(
            ObligationStatus.PENDING
            if restoration.uninstall_package is not None
            else ObligationStatus.NOT_REQUESTED
        ),
        rotation=(
            ObligationStatus.PENDING
            if restoration.rotation is not None
            else ObligationStatus.NOT_REQUESTED
        ),
        network_enabled=(
            ObligationStatus.PENDING
            if restoration.network_enabled is not None
            else ObligationStatus.NOT_REQUESTED
        ),
    )


class AdbRunner:
    def __init__(self, respond: Callable[[list[str]], tuple[int, str]]) -> None:
        self.respond = respond
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def run(self, args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        argv = list(args)
        self.calls.append((argv, kwargs))
        code, stdout = self.respond(argv)
        result = subprocess.CompletedProcess(argv, code, stdout, "")
        if kwargs.get("check") and code:
            raise subprocess.CalledProcessError(code, argv, output=stdout)
        return result


class StatefulRestoreRunner(AdbRunner):
    def __init__(self) -> None:
        self.installed = True
        self.settings = {
            "accelerometer_rotation": "0",
            "user_rotation": "0",
            "airplane_mode_on": "1",
        }
        super().__init__(self._respond)

    def _respond(self, argv: list[str]) -> tuple[int, str]:
        command = argv[3:]
        if command[:3] == ["shell", "settings", "get"]:
            return 0, self.settings.get(command[-1], "null") + "\n"
        if command[:3] == ["shell", "settings", "put"]:
            self.settings[command[-2]] = command[-1]
            return 0, ""
        if command[:3] == ["shell", "settings", "delete"]:
            self.settings.pop(command[-1], None)
            return 0, ""
        if command[:4] == ["shell", "cmd", "connectivity", "airplane-mode"]:
            self.settings["airplane_mode_on"] = "1" if command[-1] == "enable" else "0"
            return 0, ""
        if command[:3] == ["shell", "cmd", "package"] and command[3:5] == ["list", "packages"]:
            package = command[-1]
            return 0, f"package:{package}\n" if self.installed else ""
        if command[:3] == ["shell", "pm", "uninstall"]:
            self.installed = False
            return 0, "Success\n"
        if command == ["shell", "sync"]:
            return 0, ""
        raise AssertionError(f"unexpected adb argv: {argv}")


def adb_response(argv: list[str], *, installed: bool = True) -> tuple[int, str]:
    command = argv[3:]
    if command[:3] == ["shell", "settings", "get"]:
        key = command[-1]
        if key == "accelerometer_rotation":
            return 0, "1\n"
        if key == "user_rotation":
            return 0, "2\n"
        if key == "airplane_mode_on":
            return 0, "0\n"
    if command[:3] == ["shell", "settings", "put"]:
        return 0, ""
    if command[:3] == ["shell", "settings", "delete"]:
        return 0, ""
    if command[:3] == ["shell", "cmd", "connectivity"]:
        return 0, ""
    if command[:3] == ["shell", "cmd", "package"] and command[3:5] == ["list", "packages"]:
        package = command[-1]
        return 0, f"package:{package}\n" if installed else ""
    if command[:3] == ["shell", "pm", "uninstall"]:
        return 0, "Success\n"
    if command == ["shell", "sync"]:
        return 0, ""
    raise AssertionError(f"unexpected adb argv: {argv}")


def restore_executor(
    runner: AdbRunner,
    request: RecoveryRequest,
    *,
    progress: RestorationProgress | None = None,
    persist: Callable[[RestorationProgress], bool] | None = None,
) -> live_recovery_restore.RestorationExecutor:
    return live_recovery_restore.RestorationExecutor(
        runner=runner,
        adb="adb",
        device=recovered_device(),
        request=request,
        progress=progress or initial_progress(request),
        persist_progress=persist or (lambda _progress: True),
    )
