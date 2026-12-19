"""Process and console-port evidence for recovery emulator access."""

from __future__ import annotations

import socket
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import psutil

from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import (
    ProcessIdentity,
    ProcessObservationKind,
    kill_process_tree,
    observe_process,
)

_PROCESS_STOP_SECONDS = 3.0
_EMULATOR_PROCESS_PREFIXES = ("emulator", "qemu-system")


@dataclass(frozen=True)
class RecoveryLaunchHost:
    """Minimal executable lookup required by the shared emulator command builder."""

    executable: str

    def _emulator_path(self) -> str:
        return self.executable


def refuse_same_avd_processes(avd: str, scan: Callable[[str], Sequence[ProcessIdentity]]) -> None:
    """Refuse a cold boot while any live, readable emulator process uses the AVD."""
    for identity in scan(avd):
        observation = observe_process(identity)
        if observation.kind is ProcessObservationKind.UNREADABLE:
            raise LiveError("recovery process inventory is unreadable")
        if observation.kind is ProcessObservationKind.MATCHING:
            raise LiveError("reserved AVD is occupied by an unowned emulator")


def refuse_same_avd_devices(
    inventory: dict[str, str],
    avd: str,
    read_avd_name: Callable[[str], str],
) -> None:
    """Refuse a cold boot while an offline or same-AVD ADB device is listed."""
    for serial, state in inventory.items():
        if state != "device":
            raise LiveError("an offline emulator makes recovery ownership ambiguous")
        if read_avd_name(serial) == avd:
            raise LiveError("reserved AVD is occupied by an unowned emulator")


def stop_spawned_child(
    process: subprocess.Popen[str] | None,
    *,
    survivors: Sequence[psutil.Process] = (),
) -> None:
    """Stop only the process tree and survivors launched by this recovery attempt."""
    if process is not None and process.poll() is None:
        kill_process_tree(process.pid)
        process.wait(timeout=_PROCESS_STOP_SECONDS)
    for survivor in survivors:
        kill_process_tree(survivor)


def process_serial(process: psutil.Process, avd: str) -> str | None:
    """Return the emulator serial only when its retained process names the AVD and port."""
    try:
        command = process.cmdline()
    except (OSError, psutil.Error):
        return None
    if "-avd" not in command:
        return None
    avd_index = command.index("-avd")
    if avd_index + 1 >= len(command) or command[avd_index + 1] != avd:
        return None
    port = 5554
    if "-port" in command:
        try:
            port_index = command.index("-port")
            port = int(command[port_index + 1])
        except (ValueError, IndexError):
            return None
    return f"emulator-{port}"


def avd_processes(avd: str) -> list[ProcessIdentity]:
    """Find every readable emulator process for an AVD; unreadable inventory fails closed."""
    identities: list[ProcessIdentity] = []
    try:
        for process in psutil.process_iter(["pid", "create_time", "name", "cmdline"]):
            try:
                command = process.info["cmdline"]
                created = process.info["create_time"]
                pid = process.info["pid"]
                name = process.info["name"]
            except (psutil.AccessDenied, psutil.ZombieProcess) as error:
                raise LiveError("recovery process inventory is unreadable") from error
            except psutil.NoSuchProcess:
                continue
            # process_iter reports a denied cmdline as None instead of raising.
            if command is None and (name is None or _may_be_emulator(name)):
                raise LiveError("recovery process inventory is unreadable")
            if not command or "-avd" not in command:
                continue
            index = command.index("-avd")
            if index + 1 < len(command) and command[index + 1] == avd:
                if pid is None or created is None:
                    raise LiveError("recovery process inventory is unreadable")
                identities.append(ProcessIdentity(pid, created, avd))
    except psutil.Error as error:
        raise LiveError("recovery process inventory is unreadable") from error
    return identities


def _may_be_emulator(name: str) -> bool:
    return name.lower().startswith(_EMULATOR_PROCESS_PREFIXES)


def port_is_available(port: int) -> bool:
    """Require both console and adjacent ADB ports to be bindable."""
    for candidate in (port, port + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            try:
                listener.bind(("127.0.0.1", candidate))
            except OSError:
                return False
    return True


def select_console_port(inventory: dict[str, str], port_available: Callable[[int], bool]) -> int:
    """Choose an unoccupied SDK console port that can bind with its ADB port."""
    occupied = {int(serial.removeprefix("emulator-")) for serial in inventory if is_emulator_serial(serial)}
    for port in range(5554, 5683, 2):
        if port not in occupied and port_available(port):
            return port
    raise LiveError("no safe emulator console port is available")


def is_emulator_serial(serial: str) -> bool:
    """Recognize an adb emulator serial with a numeric console port."""
    prefix, separator, suffix = serial.partition("-")
    return prefix == "emulator" and bool(separator) and suffix.isdigit()
