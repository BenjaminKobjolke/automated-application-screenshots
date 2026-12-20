"""An overall deadline for commands that drive a simulator.

Every wait inside a run has its own timeout, but a single stuck system call or a hung
child process must not keep a run (and the simulator lock) for hours. The deadline
raises ``DeadlineExceeded`` in the main thread, so every ``finally`` still runs: the
simulator's settings are restored, the lock is released and the app is stopped.
"""

from __future__ import annotations

import signal
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType

# Generous: a full batch of every locale and slot takes well under an hour.
DEFAULT_MINUTES = {"capture": 120.0, "run": 120.0, "record": 30.0}


class DeadlineExceeded(BaseException):
    """The command ran longer than its overall deadline.

    Like ``KeyboardInterrupt`` it is not an ``Exception``: per-shot error handling must
    not record it and carry on; it unwinds the whole run through every ``finally``.
    """


def _supports_alarm() -> bool:
    return sys.platform != "win32" and threading.current_thread() is threading.main_thread()


@contextmanager
def deadline(minutes: float | None, what: str) -> Iterator[None]:
    """Raise ``DeadlineExceeded`` after ``minutes`` (no limit for ``None`` or off the main thread).

    There is also no limit on Windows, which has no ``SIGALRM`` and no simulator.
    A real-time timer that was already running continues afterwards.
    """
    if not minutes or not _supports_alarm():
        yield
        return

    def expire(_signum: int, _frame: FrameType | None) -> None:
        raise DeadlineExceeded(
            f"{what} exceeded its {minutes:g}-minute deadline; stopped and cleaned up "
            "(raise it with --deadline-minutes if the run is genuinely that long)"
        )

    previous = signal.signal(signal.SIGALRM, expire)
    outer_delay, outer_interval = signal.setitimer(signal.ITIMER_REAL, minutes * 60)
    started = time.monotonic()
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        if outer_delay:
            # Never 0, which would disarm it: an outer timer that is overdue fires at once.
            left = max(outer_delay - (time.monotonic() - started), 0.001)
            signal.setitimer(signal.ITIMER_REAL, left, outer_interval)
