"""Cross-process lock behavior on the current operating system."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from screenshot_tool.file_lock import file_lock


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
