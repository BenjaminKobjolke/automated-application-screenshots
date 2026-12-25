"""Read-only process scan for detached live-session servers still serving a legacy folder."""

from __future__ import annotations

import os
from pathlib import Path

import psutil

from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity

# The detached server runs as `python -m screenshot_tool.live_detached --serve <folder>`.
_SERVE_FLAG = "--serve"


def folder_server_processes(folder: Path) -> list[ProcessIdentity]:
    """Find every live-session server whose command line serves `folder`."""
    target = _normalized(folder)
    identities: list[ProcessIdentity] = []
    try:
        # create_time is left out: Windows needs ~30 ms for each process of another user.
        for process in psutil.process_iter(["pid", "cmdline"]):
            command = process.info["cmdline"]
            # shortcut: an unreadable command line (elevated or foreign process) is skipped, since
            # unrelated elevated Python processes would otherwise block every retirement; servers
            # this tool starts run as the caller and stay readable. Upgrade if servers run elevated.
            if not command or _SERVE_FLAG not in command:
                continue
            index = command.index(_SERVE_FLAG)
            if index + 1 < len(command) and _normalized(Path(command[index + 1])) == target:
                try:
                    created = process.create_time()
                except psutil.ZombieProcess:
                    raise  # a NoSuchProcess subclass, but its evidence is unreadable, not absent
                except psutil.NoSuchProcess:
                    continue
                if created is None:
                    raise LiveError("legacy resource inventory is incomplete")
                identities.append(ProcessIdentity(process.info["pid"], created, _SERVE_FLAG))
    except psutil.Error as error:
        raise LiveError("legacy resource inventory is incomplete") from error
    return identities


def _normalized(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))
