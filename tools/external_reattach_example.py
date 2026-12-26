"""Reproduce an external Android launch against an existing live session.

Use the serial returned at startup and the package installed by that session.
The caller owns session startup and cleanup. See docs/LIVE.md for a full example.
"""

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep
from typing import NoReturn, cast

from screenshot_tool.android_app_process import AndroidAppProcess
from screenshot_tool.android_sdk import find_sdk_program
from screenshot_tool.live_external_types import EXTERNAL_ATTACH_COMMAND, validate_android_package
from screenshot_tool.live_recovery_adb import AdbRunner
from screenshot_tool.live_recovery_device_identity import is_emulator_serial
from screenshot_tool.live_types import LiveError

_EXIT_WAIT = 15.0
_START_WAIT = 30.0
_ADB_TIMEOUT = 10.0
_SEND_TIMEOUT = 90.0
_POLL_SECONDS = 0.25


class _Parser(argparse.ArgumentParser):
    """Route invocation errors to the same JSON output as runtime errors."""

    def error(self, message: str) -> NoReturn:
        raise ValueError(message)


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = _Parser(description=__doc__)
    parser.add_argument("--session", required=True, type=Path)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--package", required=True)
    command_end = argv.index("--") if "--" in argv else len(argv)
    return parser.parse_args(argv[:command_end]), argv[command_end + 1 :]


def _adb_shell(adb: str, serial: str, args: list[str]) -> None:
    # Quote for the remote shell, which receives one command string from adb.
    result = subprocess.run(
        [adb, "-s", serial, "shell", shlex.join(args)],
        capture_output=True,
        check=False,
        text=True,
        timeout=_ADB_TIMEOUT,
    )
    if result.returncode != 0:
        raise LiveError(f"adb {args[0]} {args[1]} failed with exit code {result.returncode}")


def _wait_for_package(
    probe: AndroidAppProcess,
    package: str,
    *,
    running: bool,
) -> int | None:
    deadline = monotonic() + (_START_WAIT if running else _EXIT_WAIT)
    while (remaining := deadline - monotonic()) > 0:
        pids = probe.package_pids(package, min(remaining, _ADB_TIMEOUT))
        if running and len(pids) == 1:
            return pids[0]
        if not running and not pids:
            return None
        sleep(max(0.0, min(_POLL_SECONDS, deadline - monotonic())))
    action = "start as a single process" if running else "stop"
    raise LiveError(f"{package} did not {action} before the deadline")


def _send(folder: Path, command: dict[str, object]) -> dict[str, object]:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "screenshot_tool.main",
            "--live-send",
            str(folder),
            json.dumps(command),
        ],
        capture_output=True,
        check=False,
        text=True,
        timeout=_SEND_TIMEOUT,
    )
    reply = json.loads(result.stdout)
    if not isinstance(reply, dict):
        raise LiveError("live session returned an invalid response")
    if result.returncode != 0 or reply.get("ok") is not True:
        raise LiveError(str(reply.get("error") or reply.get("reason") or "live command failed"))
    return reply


def _reproduce(args: argparse.Namespace, intent: list[str]) -> dict[str, object]:
    package = validate_android_package(args.package)
    if not is_emulator_serial(args.serial):
        raise ValueError("serial must be the Android emulator serial returned at live start")
    adb = find_sdk_program("adb", "platform-tools", os.environ)
    probe = AndroidAppProcess(cast(AdbRunner, subprocess), adb, args.serial)
    _adb_shell(adb, args.serial, ["am", "force-stop", package])
    _wait_for_package(probe, package, running=False)
    if not intent:
        intent = [
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
            "-p",
            package,
        ]
    _adb_shell(adb, args.serial, ["am", "start", *intent])
    pid = _wait_for_package(probe, package, running=True)
    attach: dict[str, object] = {"command": EXTERNAL_ATTACH_COMMAND, "package": package, "pid": pid}
    original = _send(args.session, attach).get("app")
    if (
        not isinstance(original, dict)
        or original.get("package") != package
        or original.get("pid") != pid
    ):
        raise LiveError("reattach did not confirm the requested app process")
    _send(args.session, {"command": "read_text"})
    if _send(args.session, attach).get("app") != original:
        raise LiveError("app identity changed between external attach replies")
    return {"ok": True, "app": original}


def main(argv: list[str] | None = None) -> int:
    """Print one JSON result and report success or failure to the caller."""
    try:
        args, intent = _parse_args(sys.argv[1:] if argv is None else argv)
        summary = _reproduce(args, intent)
    except subprocess.TimeoutExpired:
        summary = {"ok": False, "error": "subprocess timed out"}
    except (LiveError, OSError, ValueError) as error:
        summary = {"ok": False, "error": str(error)}
    sys.stdout.write(json.dumps(summary) + "\n")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
