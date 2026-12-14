"""Process-tree termination used by long-running child processes."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TypeAlias

import psutil

ProcessHandle: TypeAlias = psutil.Process


class ProcessObservationKind(str, Enum):
    """Evidence available for the process recorded in an ownership file."""

    MATCHING = "matching"
    ABSENT = "absent"
    REUSED = "reused"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class ProcessObservation:
    """Typed process evidence; only MATCHING carries a retained process handle."""

    kind: ProcessObservationKind
    process: ProcessHandle | None = None


@dataclass(frozen=True)
class ProcessIdentity:
    """PID identity guarded against reuse by process start time and command marker."""

    pid: int
    create_time: float
    marker: str

    @classmethod
    def capture(cls, pid: int, marker: str) -> ProcessIdentity:
        """Capture stable process evidence for a PID and expected command marker."""
        process = psutil.Process(pid)
        return cls(pid=pid, create_time=process.create_time(), marker=marker)

    def is_alive_match(self) -> bool:
        """Return true only when PID, process creation time and command marker match."""
        return observe_process(self).kind is ProcessObservationKind.MATCHING


def observe_process(identity: ProcessIdentity) -> ProcessObservation:
    """Classify a recorded process without treating unreadable evidence as absence."""
    try:
        process = psutil.Process(identity.pid)
        if process.create_time() != identity.create_time:
            return ProcessObservation(ProcessObservationKind.REUSED)
        if identity.marker and identity.marker not in " ".join(process.cmdline()):
            return ProcessObservation(ProcessObservationKind.UNREADABLE)
    except (psutil.AccessDenied, psutil.ZombieProcess, OSError):
        return ProcessObservation(ProcessObservationKind.UNREADABLE)
    except psutil.NoSuchProcess:
        return ProcessObservation(ProcessObservationKind.ABSENT)
    return ProcessObservation(ProcessObservationKind.MATCHING, process)


def kill_process_tree(process_or_pid: ProcessHandle | int) -> None:
    """Kill a retained process and guarded descendants, retrying proven survivors."""
    try:
        root = psutil.Process(process_or_pid) if isinstance(process_or_pid, int) else process_or_pid
        root_created = root.create_time()
        children = root.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    child_identities: list[tuple[ProcessHandle, float]] = []
    for child in children:
        try:
            child_identities.append((child, child.create_time()))
        except psutil.NoSuchProcess:
            continue
    for child, created in child_identities:
        _kill_if_same_process(child, created)
    _kill_if_same_process(root, root_created)
    processes = [child for child, _ in child_identities] + [root]
    gone, alive = psutil.wait_procs(processes, timeout=2)
    del gone
    identities = {id(child): created for child, created in child_identities}
    identities[id(root)] = root_created
    for process in alive:
        _kill_if_same_process(process, identities[id(process)])


def _kill_if_same_process(process: ProcessHandle, create_time: float) -> None:
    """Use the retained handle and recheck its OS creation identity before killing."""
    try:
        if process.create_time() == create_time and process.is_running():
            process.kill()
    except psutil.NoSuchProcess:
        return
