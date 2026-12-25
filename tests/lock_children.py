"""Child interpreters for cross-process lock tests, driven over pipes with a bounded lifetime."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Timer

ROOT = Path(__file__).parents[1]
CHILD_LIFETIME_SECONDS = 60.0


@contextmanager
def child_python(code: str, *args: str) -> Iterator[subprocess.Popen[str]]:
    """Run code in a child whose pipe reads end when its lifetime expires."""
    with subprocess.Popen(
        [sys.executable, "-u", "-c", code, *args],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as process:
        watchdog = Timer(CHILD_LIFETIME_SECONDS, process.kill)
        watchdog.start()
        try:
            yield process
        finally:
            watchdog.cancel()
            process.kill()


def send_line(process: subprocess.Popen[str], line: str = "") -> None:
    """Send one line to the child."""
    assert process.stdin is not None
    process.stdin.write(line + "\n")
    process.stdin.flush()


def read_line(process: subprocess.Popen[str]) -> str:
    """Read one line from the child; an ended child yields an empty string."""
    assert process.stdout is not None
    return process.stdout.readline().strip()
