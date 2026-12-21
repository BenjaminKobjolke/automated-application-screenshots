"""Shared subprocess helpers for the owned start, stop and legacy retirement race tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from android_fake_helpers import install_fake_android
from live_detached_helpers import ROOT

OWNER = "race-owner"


def isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    state = install_fake_android(tmp_path, monkeypatch, request)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))
    return state


def race_avd() -> str:
    return f"Race_{uuid4().hex[:12]}"


def owned_request(tmp_path: Path, avd: str, attempt: str = "attempt-1") -> Path:
    path = tmp_path / f"request-{attempt}.json"
    path.write_text(json.dumps({"schema_version": 1, "attempt_id": attempt, "app_generation": "a" * 32,
                                "slot": 1, "expected_avd": avd}), encoding="utf-8")
    return path


def driver_env(owner: str, **extra: str) -> dict[str, str]:
    return os.environ.copy() | {"TICKETS_SHARED_DRIVER_OWNER": owner} | extra


def run_cli(*args: str, owner: str = OWNER, timeout: int = 60, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "screenshot_tool.main", *args], cwd=ROOT,
                          env=driver_env(owner, **extra), capture_output=True, text=True, timeout=timeout)


def owned_start(config: Path, folder: Path, request: Path, owner: str = OWNER) -> subprocess.CompletedProcess[str]:
    return run_cli("--config", str(config), "--live-start", str(folder), "--owned-start-request", str(request),
                owner=owner)


def replay_result(folder: Path, request: Path) -> subprocess.CompletedProcess[str]:
    return run_cli("--live-owned-start-result", str(folder), "--owned-start-request", str(request))


def owned_stop(folder: Path, generation: str | None = None, owner: str = OWNER) -> subprocess.CompletedProcess[str]:
    extra = () if generation is None else ("--expected-generation", generation)
    return run_cli("--live-stop-owned", str(folder), *extra, owner=owner, timeout=60)


def reply_of(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    assert result.stdout.strip(), result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def launched_count(state: Path) -> int:
    running = state / "running"
    return len(list(running.iterdir())) if running.exists() else 0



def held_reservations(tmp_path: Path) -> list[dict[str, object]]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in (tmp_path / "reservations").glob("avd-*.json")]

