"""Reusable helpers for detached live-session integration tests."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryFile
from typing import TextIO

import psutil

from screenshot_tool.process_tree import kill_process_tree

ROOT = Path(__file__).parents[2]
FAKE_DAEMON = ROOT / "tests" / "fixtures" / "fake_flutter_daemon.py"


@dataclass(frozen=True)
class CapturedCommand:
    """Wait for a test command's own exit and collect its captured output."""

    process: subprocess.Popen[bytes]
    stdout: TextIO
    stderr: TextIO

    def result(self, timeout: float = 120) -> subprocess.CompletedProcess[str]:
        returncode = self.process.wait(timeout=timeout)
        self.stdout.seek(0)
        self.stderr.seek(0)
        return subprocess.CompletedProcess(
            self.process.args, returncode, self.stdout.read(), self.stderr.read()
        )


@contextmanager
def capture_command(
    args: list[str], *, env: Mapping[str, str] | None = None
) -> Iterator[CapturedCommand]:
    """Capture into files so descendants cannot hold a pipe read open past a timeout."""
    with (
        TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as stdout,
        TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as stderr,
    ):
        process = subprocess.Popen(args, cwd=ROOT, env=env, stdout=stdout, stderr=stderr)
        try:
            yield CapturedCommand(process, stdout, stderr)
        finally:
            if process.poll() is None:
                kill_process_tree(process.pid)
                process.wait(timeout=5)


def available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def write_config(
    tmp_path: Path, *, flutter: list[str] | None = None, avd: str = "Fake_AVD"
) -> Path:
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "output_dir": "output",
                "live": {
                    "target": "android_emulator",
                    "avd": avd,
                    "devices": {"tablet": "Fake_Tablet"},
                    "port": available_port(),
                    "flutter": flutter or [sys.executable, str(FAKE_DAEMON)],
                    "project_dir": str(tmp_path),
                    "app_settings": {"demo_account_token": "owner"},
                    "start_timeout": 10,
                },
            }
        ),
        encoding="utf-8",
    )
    return config


def call(
    *args: str, timeout: int = 120, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    with capture_command([sys.executable, "-m", "screenshot_tool.main", *args], env=env) as command:
        return command.result(timeout)


def start(config: Path, folder: Path, *extra: str) -> dict[str, object]:
    result = call("--config", str(config), "--live-start", str(folder), *extra)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def send(folder: Path, command: dict[str, object]) -> dict[str, object]:
    result = call("--live-send", str(folder), json.dumps(command))
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def stop(folder: Path) -> subprocess.CompletedProcess[str]:
    return call("--live-stop", str(folder))


def running(state: Path) -> list[Path]:
    running_dir = state / "running"
    return sorted(running_dir.iterdir()) if running_dir.exists() else []


def wait_for_process_exit(pid: int) -> bool:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not psutil.pid_exists(pid):
            return True
        time.sleep(0.1)
    return not psutil.pid_exists(pid)
