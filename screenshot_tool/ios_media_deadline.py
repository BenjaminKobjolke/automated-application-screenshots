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
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType

from .live_types import LiveError

# Generous: a full batch of every locale and slot takes well under an hour.
DEFAULT_MINUTES = {"capture": 120.0, "run": 120.0, "record": 30.0}


class DeadlineExceeded(BaseException):  # noqa: N818 - stops the run like Ctrl-C
    """The command ran longer than its overall deadline.

    Like ``KeyboardInterrupt`` it is not an ``Exception``: per-shot error handling must
    not record it and carry on; it unwinds the whole run through every ``finally``.
    """


@contextmanager
def deadline(minutes: float | None, what: str) -> Iterator[None]:
    """Raise ``DeadlineExceeded`` after ``minutes`` (no limit for ``None`` or off the main thread)."""
    if not minutes or threading.current_thread() is not threading.main_thread():
        yield
        return

    if sys.platform == "win32":
        raise LiveError("Timed iOS simulator operations require macOS")

    def expire(_signum: int, _frame: FrameType | None) -> None:
        raise DeadlineExceeded(
            f"{what} exceeded its {minutes:g}-minute deadline; stopped and cleaned up "
            "(raise it with --deadline-minutes if the run is genuinely that long)"
        )

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, minutes * 60)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
