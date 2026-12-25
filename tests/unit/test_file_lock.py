"""Cross-process lock behavior on the current operating system."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from lock_children import child_python, read_line, send_line

from screenshot_tool import file_lock as file_lock_module
from screenshot_tool.file_lock import file_lock

# Locks byte zero of an empty file natively, as a process that has just created it does.
_EMPTY_FILE_HOLDER = """
import msvcrt, sys
with open(sys.argv[1], "a+b") as handle:
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    print("locked")
    sys.stdin.readline()
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
print("released")
sys.stdin.readline()
"""


def test_second_process_waits_for_an_held_lock_without_reading_locked_bytes(tmp_path: Path):
    lock_path = tmp_path / "shared.lock"
    child_code = (
        "from pathlib import Path\n"
        "from screenshot_tool.file_lock import file_lock\n"
        f"with file_lock(Path({str(lock_path)!r}), timeout=2):\n"
        "    print('acquired')\n"
    )

    with file_lock(lock_path):
        child = subprocess.Popen(
            [sys.executable, "-c", child_code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        time.sleep(0.2)
        assert child.poll() is None

    stdout, stderr = child.communicate(timeout=5)
    assert child.returncode == 0, stdout + stderr
    assert stdout.strip() == "acquired"


@pytest.mark.windows
def test_held_empty_file_times_out_and_can_be_acquired_after_release(tmp_path: Path) -> None:
    lock_path = tmp_path / "shared.lock"
    with child_python(_EMPTY_FILE_HOLDER, str(lock_path)) as holder:
        assert read_line(holder) == "locked"
        with pytest.raises(TimeoutError), file_lock(lock_path, timeout=0.1):
            pytest.fail("entered while another process held the lock")

        send_line(holder)
        assert read_line(holder) == "released"
        with file_lock(lock_path, timeout=0):
            assert lock_path.stat().st_size == 0


@pytest.mark.windows
def test_waiter_on_a_held_empty_file_enters_once_it_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "shared.lock"
    polls: list[float] = []
    with child_python(_EMPTY_FILE_HOLDER, str(lock_path)) as holder:
        assert read_line(holder) == "locked"

        def release_on_first_poll(seconds: float) -> None:
            polls.append(seconds)
            if len(polls) == 1:
                send_line(holder)
                assert read_line(holder) == "released"

        monkeypatch.setattr(
            file_lock_module,
            "time",
            SimpleNamespace(monotonic=time.monotonic, sleep=release_on_first_poll),
        )
        with file_lock(lock_path, timeout=10):
            assert polls


@pytest.mark.parametrize("content", [b"", b"\0pid 1: holder text"])
def test_locking_repeatedly_leaves_the_file_content_alone(tmp_path: Path, content: bytes) -> None:
    lock_path = tmp_path / "shared.lock"
    lock_path.write_bytes(content)

    for _ in range(3):
        with file_lock(lock_path, timeout=0):
            pass
        assert lock_path.read_bytes() == content


def test_lock_is_released_when_the_protected_body_raises(tmp_path: Path) -> None:
    lock_path = tmp_path / "shared.lock"
    with pytest.raises(RuntimeError, match="body failed"), file_lock(lock_path):
        raise RuntimeError("body failed")

    with file_lock(lock_path, timeout=0):
        pass


def test_waiter_that_times_out_leaves_the_holder_lock_in_place(tmp_path: Path) -> None:
    lock_path = tmp_path / "shared.lock"
    with file_lock(lock_path):
        for _ in range(2):
            with pytest.raises(TimeoutError), file_lock(lock_path, timeout=0):
                pytest.fail("entered while the lock was held")

    with file_lock(lock_path, timeout=0):
        pass
