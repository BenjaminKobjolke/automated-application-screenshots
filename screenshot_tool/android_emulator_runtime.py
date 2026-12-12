"""Low-level ADB and process operations for Android emulator sessions."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any, Protocol

import psutil

from screenshot_tool.live_types import LiveError

ADB_TIMEOUT_SECONDS = 30.0
_BOOT_POLL_SECONDS = 1.0
UNAUTHORIZED_GRACE_SECONDS = 60.0
_UNAUTHORIZED_STATE = "unauthorized"
_ONLINE_STATE = "device"
_PROCESS_STOP_TIMEOUT = 3.0
_STAY_ON_SETTING = "stay_on_while_plugged_in"


class CommandRunner(Protocol):
    """Subprocess operations used by emulator runtime helpers."""

    def run(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]: ...


def run_adb(
    runner: CommandRunner, args: list[str], **kwargs: Any
) -> subprocess.CompletedProcess[str]:
    """Run one adb command with a finite default timeout and a useful failure."""
    kwargs.setdefault("timeout", ADB_TIMEOUT_SECONDS)
    try:
        return runner.run(args, **kwargs)
    except subprocess.TimeoutExpired as error:
        command = " ".join(str(part) for part in args)
        raise LiveError(f"adb command timed out: {command}") from error


def adb_device_states(
    runner: CommandRunner, adb: str, timeout: float | None = None
) -> dict[str, str]:
    """Return every Android emulator serial reported by adb with its state."""
    result = run_adb(
        runner,
        [adb, "devices"],
        capture_output=True,
        check=True,
        text=True,
        timeout=ADB_TIMEOUT_SECONDS if timeout is None else timeout,
    )
    states: dict[str, str] = {}
    for line in result.stdout.splitlines()[1:]:
        columns = line.split()
        if len(columns) >= 2 and columns[0].startswith("emulator-"):
            states[columns[0]] = columns[1]
    return states


def online_serials(states: dict[str, str]) -> list[str]:
    """Return the serials of a device-state map that adb lists as online."""
    return [serial for serial, state in states.items() if state == _ONLINE_STATE]


def _fail_if_unauthorized_too_long(serial: str, first_seen: float) -> None:
    if time.monotonic() - first_seen >= UNAUTHORIZED_GRACE_SECONDS:
        raise LiveError(
            f"Android emulator {serial} is unauthorized in adb: "
            "approve 'Allow USB debugging' on the emulator screen once"
        )


def avd_name(runner: CommandRunner, adb: str, serial: str) -> str:
    """Return the AVD name associated with an emulator serial, if known."""
    result = run_adb(
        runner,
        [adb, "-s", serial, "emu", "avd", "name"],
        capture_output=True,
        check=False,
        text=True,
    )
    return next((line.strip() for line in result.stdout.splitlines() if line.strip()), "")


def wait_for_serial(
    process: subprocess.Popen[str] | None,
    timeout: float,
    list_states: Callable[[float], dict[str, str]],
    ignore: set[str] | None = None,
) -> str:
    """Wait until a newly launched emulator appears online in adb."""
    deadline = time.monotonic() + timeout
    ignored = ignore or set()
    first_unauthorized: dict[str, float] = {}
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError("Android emulator exited before connecting to adb")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        states = {
            serial: state
            for serial, state in list_states(min(remaining, ADB_TIMEOUT_SECONDS)).items()
            if serial not in ignored
        }
        available = online_serials(states)
        if available:
            return available[0]
        now = time.monotonic()
        first_unauthorized = {
            serial: first_unauthorized.get(serial, now)
            for serial, state in states.items()
            if state == _UNAUTHORIZED_STATE
        }
        for serial, first_seen in first_unauthorized.items():
            _fail_if_unauthorized_too_long(serial, first_seen)
        time.sleep(min(_BOOT_POLL_SECONDS, max(0, deadline - time.monotonic())))
    raise TimeoutError("Android emulator did not connect to adb before timeout")


def wait_for_boot(runner: CommandRunner, adb: str, serial: str, timeout: float) -> None:
    """Wait for adb connectivity and the Android boot-completed property."""
    deadline = time.monotonic() + timeout
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(f"Android emulator {serial} did not become available before timeout")
    try:
        runner.run(
            [adb, "-s", serial, "wait-for-device"],
            capture_output=True,
            check=True,
            text=True,
            timeout=remaining,
        )
    except subprocess.TimeoutExpired as error:
        raise TimeoutError(
            f"Android emulator {serial} did not become available before timeout"
        ) from error
    unauthorized_since: float | None = None
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            # A fresh Google Play image may answer getprop with an error while adbd restarts.
            result = runner.run(
                [adb, "-s", serial, "shell", "getprop", "sys.boot_completed"],
                capture_output=True,
                check=False,
                text=True,
                timeout=remaining,
            )
        except subprocess.TimeoutExpired as error:
            raise TimeoutError(
                f"Android emulator {serial} did not finish booting before timeout"
            ) from error
        if result.returncode == 0 and result.stdout.strip() == "1":
            return
        if result.returncode != 0 and _UNAUTHORIZED_STATE in (result.stderr or ""):
            if unauthorized_since is None:
                unauthorized_since = time.monotonic()
            _fail_if_unauthorized_too_long(serial, unauthorized_since)
        else:
            unauthorized_since = None
        time.sleep(min(_BOOT_POLL_SECONDS, max(0, deadline - time.monotonic())))
    raise TimeoutError(f"Android emulator {serial} did not finish booting before timeout")


def keep_awake(runner: CommandRunner, adb: str, serial: str) -> str | None:
    """Keep the emulator awake and return its previous stay-on setting."""
    saved_stay_on = read_stay_on_setting(runner, adb, serial)
    set_stay_on(runner, adb, serial, True)
    wake_and_dismiss(runner, adb, serial)
    return saved_stay_on


def read_stay_on_setting(runner: CommandRunner, adb: str, serial: str) -> str | None:
    """Read the selected emulator's stay-on setting without changing it."""
    result = run_adb(
        runner,
        [adb, "-s", serial, "shell", "settings", "get", "global", _STAY_ON_SETTING],
        capture_output=True,
        check=True,
        text=True,
    )
    saved_stay_on = result.stdout.strip()
    return None if saved_stay_on == "null" else saved_stay_on


def set_stay_on(runner: CommandRunner, adb: str, serial: str, enabled: bool) -> None:
    """Change only the selected emulator's stay-on setting."""
    command = "true" if enabled else "false"
    run_adb(
        runner,
        [adb, "-s", serial, "shell", "svc", "power", "stayon", command],
        capture_output=True,
        check=True,
        text=True,
    )


def wake_and_dismiss(runner: CommandRunner, adb: str, serial: str) -> None:
    """Repeat wake and keyguard dismissal without changing the saved setting."""
    from screenshot_tool.android_device_lock import wake_and_dismiss as wake_device

    wake_device(runner, adb, serial)


def kill_process_tree(pid: int) -> None:
    """Kill an emulator process and its descendants if they still exist."""
    try:
        root = psutil.Process(pid)
        children = root.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    for process in [*children, root]:
        with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            process.kill()
    psutil.wait_procs([*children, root], timeout=_PROCESS_STOP_TIMEOUT)
