"""Process-tree termination used by long-running child processes."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass

import psutil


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
        try:
            process = psutil.Process(self.pid)
            return process.create_time() == self.create_time and self.marker in " ".join(process.cmdline())
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return False


def kill_process_tree(pid: int) -> None:
    """Terminate a process and its descendants, retrying survivors once."""
    try:
        root = psutil.Process(pid)
        children = root.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    for child in children:
        with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            child.kill()
    with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
        root.kill()
    gone, alive = psutil.wait_procs([*children, root], timeout=2)
    del gone
    for process in alive:
        with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            process.kill()
