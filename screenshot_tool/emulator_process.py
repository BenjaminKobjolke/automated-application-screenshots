"""Shared, narrowly guarded creation boundary for Android emulator processes."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol

from screenshot_tool.emulator_launch_environment import build_emulator_environment
from screenshot_tool.windows_dll_search import emulator_dll_search_guard


class EmulatorRunner(Protocol):
    def Popen(self, args: Sequence[str], **kwargs: object) -> subprocess.Popen[str]: ...


def _cwd() -> str:
    return os.getcwd()


def launch_emulator(
    runner: EmulatorRunner,
    command: Sequence[str],
    environ: Mapping[str, str],
    *,
    stdout: object = None,
    stderr: object = None,
) -> subprocess.Popen[str]:
    """Create and return the actual emulator process, guarding inherited DLL state."""
    current_dir = _cwd()
    cwd = current_dir
    if current_dir and not build_emulator_environment({"PATH": current_dir}):
        cwd = str(Path(command[0]).resolve().parent)
    process: subprocess.Popen[str] | None = None
    try:
        with emulator_dll_search_guard() as dll_directory:
            child_env = build_emulator_environment(environ, dll_directory)
            process = runner.Popen(command, stdout=stdout, stderr=stderr, env=child_env, cwd=cwd)
    except Exception:
        if process is not None:
            from screenshot_tool.android_emulator_runtime import kill_process_tree

            kill_process_tree(process.pid)
        raise
    return process
