"""What a store-media run was made with, so a resume cannot mix different conditions.

Recorded once per run: the tool's and the app source's revisions (``<commit>``, or
``<commit>+dirty-<hash>`` where the hash covers the uncommitted diff and the untracked
files' names and bytes, so further edits before a resume are a different environment), the Xcode version, the fixture revision, the app settings and
what the display shows (appearance, Dynamic Type, status bar date and time). Per slot:
the simulator's model, iOS version and runtime build. No machine paths, account names
or device names beyond the dedicated simulator's own name.

A resume compares everything; any difference refuses the resume with what changed.
The app build itself is bound separately (``ios_app_bundle``).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .ios_simulator import SimctlRun, SimulatorDevice
from .live_types import LiveError

UNKNOWN = "unknown"
Command = Callable[[list[str]], str]


def run_command(args: list[str]) -> str:
    """stdout of ``args``, or ``""`` when the command is missing or fails.

    Output is decoded leniently: a diff of a Latin-1 file must not stop a run.
    """
    try:
        result = subprocess.run(args, capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.decode("utf-8", "surrogateescape") if result.returncode == 0 else ""


def source_revision(directory: Path, command: Command = run_command) -> str:
    """``<commit>`` or ``<commit>+dirty-<hash>`` of the Git checkout holding ``directory``.

    The whole repository counts, with paths from its top: callers pass a subfolder.
    """
    git = ["git", "-C", str(directory)]
    head = command([*git, "rev-parse", "HEAD"]).strip()
    if not head:
        return UNKNOWN
    # --branch always prints a "## " line, so empty output means git failed: not clean.
    status = command([*git, "status", "--porcelain", "--branch", "--untracked-files=all", ":/"])
    if not status.strip():
        return f"{head}+unverified"
    if all(line.startswith("## ") for line in status.splitlines() if line):
        return head
    diff = command([*git, "diff", "HEAD", "--binary"])
    listing = command(
        [*git, "ls-files", "-z", "--others", "--exclude-standard", "--full-name", ":/"]
    )
    untracked = sorted(name for name in listing.split("\0") if name)
    # The status is hashed too, so a failed diff or listing still reads as dirty; not its
    # branch line, whose ahead/behind counts change on a fetch or push.
    changes = "\n".join(line for line in status.splitlines() if not line.startswith("## "))
    digest = hashlib.sha256(changes.encode("utf-8", "surrogateescape"))
    digest.update(diff.encode("utf-8", "surrogateescape"))
    top = Path(command([*git, "rev-parse", "--show-toplevel"]).strip() or directory)
    for name in untracked:
        digest.update(b"\0" + name.encode("utf-8", "surrogateescape") + b"\0")
        try:
            digest.update((top / name).read_bytes())
        except OSError:
            digest.update(b"<unreadable>")
    return f"{head}+dirty-{digest.hexdigest()[:12]}"


def xcode_version(command: Command = run_command) -> str:
    """``26.2 (17C52)`` from ``xcodebuild -version``."""
    lines = command(["xcodebuild", "-version"]).split("\n")
    version = lines[0].removeprefix("Xcode ").strip() if lines and lines[0] else ""
    build = lines[1].removeprefix("Build version ").strip() if len(lines) > 1 else ""
    return f"{version} ({build})" if version and build else UNKNOWN


def run_environment(
    profile_source: Path,
    tool_directory: Path,
    fixture_revision: str | None,
    app_settings: Mapping[str, Any],
    display: Mapping[str, object],
    command: Command = run_command,
) -> dict[str, object]:
    """The run-wide part of the environment."""
    return {
        "tool_revision": source_revision(tool_directory, command),
        "app_source_revision": source_revision(profile_source.parent, command),
        "xcode": xcode_version(command),
        "fixture_revision": fixture_revision or UNKNOWN,
        "app_settings": dict(app_settings),
        **display,
    }


def device_facts(device: SimulatorDevice, run: SimctlRun) -> dict[str, str]:
    """Model, iOS version and runtime build of one simulator."""
    return {
        "udid": device.udid,
        "name": device.name,
        "device_type": device.device_type.rsplit(".", 1)[-1],
        "runtime": device.runtime_version,
        "runtime_build": _runtime_build(device.runtime, run),
    }


def check_same(recorded: Mapping[str, object], current: Mapping[str, object], what: str) -> None:
    """Refuse when anything material differs, naming the changed keys.

    A revision that could not be verified (``+unverified``) proves nothing, even when it
    equals the recorded one.
    """
    unverified = sorted(
        key
        for key in set(recorded) | set(current)
        if any(str(v).endswith("+unverified") for v in (recorded.get(key), current.get(key)))
    )
    if unverified:
        raise LiveError(
            f"{what} could not be verified ({', '.join(unverified)}: git status failed); "
            "start a new run"
        )
    changed = sorted(
        key for key in set(recorded) | set(current) if recorded.get(key) != current.get(key)
    )
    if changed:
        details = "; ".join(
            f"{key}: {recorded.get(key, '-')} -> {current.get(key, '-')}" for key in changed
        )
        raise LiveError(f"{what} changed since this run started ({details}); start a new run")


def _runtime_build(runtime: str, run: SimctlRun) -> str:
    result = run(["list", "runtimes", "--json"], 60.0)
    try:
        runtimes = json.loads(result.stdout).get("runtimes", [])
    except (json.JSONDecodeError, AttributeError):
        return UNKNOWN
    for item in runtimes:
        if item.get("identifier") == runtime:
            return f"{item.get('version', '?')} ({item.get('buildversion', '?')})"
    return UNKNOWN
