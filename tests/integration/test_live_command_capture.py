"""Verify that detached descendants cannot block test command output collection."""

from __future__ import annotations

import sys
from pathlib import Path

import psutil
from live_detached_helpers import capture_command

_LAUNCH_CHILD = """
import subprocess
import sys

child = subprocess.Popen([sys.executable, "-c", *sys.argv[1:]])
print(child.pid)
"""

_KEEP_OUTPUT_OPEN = """
import sys
import time
from pathlib import Path

release = Path(sys.argv[1])
deadline = time.monotonic() + 15
while not release.exists() and time.monotonic() < deadline:
    time.sleep(0.02)
"""


def test_capture_returns_while_descendant_keeps_output_open(tmp_path: Path) -> None:
    release = tmp_path / "release"
    args = [sys.executable, "-c", _LAUNCH_CHILD, _KEEP_OUTPUT_OPEN, str(release)]
    try:
        with capture_command(args) as command:
            result = command.result(timeout=5)
        assert result.returncode == 0, result.stderr
        descendant = psutil.Process(int(result.stdout))
        assert descendant.is_running()
    finally:
        release.touch()
    descendant.wait(timeout=5)
