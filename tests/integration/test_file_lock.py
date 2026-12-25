"""File lock exclusion between real processes on first use and after a holder dies."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path

import psutil
import pytest
from lock_children import child_python, read_line, send_line

from screenshot_tool.file_lock import file_lock

CONTENDERS = 6
ROUNDS = 10

# Each received path is one round. Contenders spin on the start file so that one event releases
# them all; the exclusive marker fails when two bodies overlap.
_CONTENDER = """
import os, sys, time
from pathlib import Path
from screenshot_tool.file_lock import file_lock

print("ready")
for line in sys.stdin:
    path = Path(line.strip())
    marker = path.with_suffix(".marker")
    start = path.with_suffix(".start")
    print("waiting")
    while not start.exists():
        pass
    with file_lock(path, timeout=20, poll_interval=0.001):
        os.close(os.open(marker, os.O_CREAT | os.O_EXCL))
        time.sleep(0.005)
        marker.unlink()
    print("entered")
"""

_HOLDER = """
import os, sys
from pathlib import Path
from screenshot_tool.file_lock import file_lock

with file_lock(Path(sys.argv[1])):
    print(os.getpid())
    sys.stdin.readline()
"""


def test_simultaneous_first_users_of_a_new_lock_file_each_enter_alone(tmp_path: Path) -> None:
    with ExitStack() as stack:
        contenders = [stack.enter_context(child_python(_CONTENDER)) for _ in range(CONTENDERS)]
        assert [read_line(child) for child in contenders] == ["ready"] * CONTENDERS

        for number in range(ROUNDS):
            lock_path = tmp_path / f"round-{number}.lock"
            for child in contenders:
                send_line(child, str(lock_path))
            assert [read_line(child) for child in contenders] == ["waiting"] * CONTENDERS
            assert not lock_path.exists()

            lock_path.with_suffix(".start").touch()
            assert [read_line(child) for child in contenders] == ["entered"] * CONTENDERS


def test_lock_is_free_again_after_its_holder_process_is_killed(tmp_path: Path) -> None:
    lock_path = tmp_path / "shared.lock"
    with child_python(_HOLDER, str(lock_path)) as holder:
        # The reported pid is the interpreter itself, not the venv launcher in front of it.
        holder_pid = int(read_line(holder))
        with pytest.raises(TimeoutError), file_lock(lock_path, timeout=0):
            pytest.fail("entered while another process held the lock")

        psutil.Process(holder_pid).kill()

        with file_lock(lock_path, timeout=10):
            assert lock_path.exists()
