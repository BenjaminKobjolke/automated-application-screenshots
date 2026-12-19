"""Protected standalone Android emulator startup adapter."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from collections.abc import Mapping, Sequence

from screenshot_tool.android_sdk import find_sdk_program
from screenshot_tool.emulator_launch_environment import build_emulator_environment
from screenshot_tool.emulator_process import launch_emulator


class _DetachedRunner:
    """Apply Windows detached-process flags while retaining subprocess' Popen handle."""

    @staticmethod
    def Popen(command: Sequence[str], **kwargs: object) -> subprocess.Popen[str]:
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        return subprocess.Popen(command, **kwargs)  # type: ignore[arg-type]


def _arguments(argv: Sequence[str]) -> tuple[str | None, str | None]:
    if len(argv) > 2:
        raise ValueError("Usage: start_emulator.bat [avd_name] [port]")
    return (argv[0] if argv and argv[0] else None, argv[1] if len(argv) > 1 else None)


def _extra_args(environ: Mapping[str, str]) -> list[str]:
    return shlex.split(environ.get("EMULATOR_EXTRA_ARGS", ""), posix=False)


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    """Validate an exact AVD name and start it detached; return a batch-compatible code."""
    source = dict(os.environ if environ is None else environ)
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        avd, port = _arguments(args)
        cleaned = build_emulator_environment(source)
        emulator = find_sdk_program("emulator", "emulator", cleaned)
        listed = subprocess.run(
            [emulator, "-list-avds"], env=cleaned, capture_output=True, text=True, check=False
        )
        if listed.returncode:
            raise RuntimeError("emulator -list-avds failed")
        names = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
        if avd is None:
            avd = names[0] if names else None
        if avd not in names:
            requested = avd or "(none)"
            print(f"ERROR: no AVD named {requested}. Run \"emulator -list-avds\" to see the names.")
            return 1
        command = [emulator, "-avd", avd, "-no-snapshot-load", "-no-snapshot-save", "-crash-report-mode", "disabled"]
        if port:
            command.extend(["-port", port])
        command.extend(_extra_args(source))
        print(f"Starting emulator {avd} ...")
        launch_emulator(
            _DetachedRunner(),
            command,
            cleaned,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
