"""Helpers for running Android emulator integration cases without an SDK."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import psutil
import pytest

FAKE_SDK = Path(__file__).parents[1] / "fixtures" / "fake_android_sdk.py"


def install_fake_android(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest | None = None,
) -> Path:
    """Install adb/emulator shims and return their isolated state folder."""
    sdk_bin = tmp_path / "sdk-bin"
    sdk_bin.mkdir()
    state = tmp_path / "android-state"
    state.mkdir()
    (state / "calls.lock").write_bytes(b"\0")
    for name in ("adb", "emulator"):
        if os.name == "nt":
            shim = sdk_bin / f"{name}.bat"
            shim.write_text(
                f'@"{sys.executable}" "{FAKE_SDK}" {name} %*\n', encoding="utf-8"
            )
        else:
            shim = sdk_bin / name
            shim.write_text(
                f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_SDK}" {name} "$@"\n',
                encoding="utf-8",
            )
            shim.chmod(0o755)

    monkeypatch.setenv("PATH", str(sdk_bin) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.delenv("ANDROID_HOME", raising=False)
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    monkeypatch.setenv("FAKE_ANDROID_STATE", str(state))
    if request is not None:
        request.addfinalizer(lambda: _stop_fake_emulators(state))
    return state


def seed_avd_state(
    state: Path,
    avd: str,
    *,
    packages: list[str] | None = None,
    settings: dict[str, dict[str, str]] | None = None,
    snapshot_packages: list[str] | None = None,
) -> Path:
    """Seed durable emulator data and, optionally, deliberately stale snapshot data."""
    disk = state / "disk" / avd
    disk.mkdir(parents=True, exist_ok=True)
    (disk / "packages.json").write_text(
        json.dumps(packages or []), encoding="utf-8"
    )
    (disk / "settings.json").write_text(
        json.dumps(settings or {}), encoding="utf-8"
    )
    if snapshot_packages is not None:
        snapshot = state / "snapshots" / avd
        snapshot.mkdir(parents=True, exist_ok=True)
        (snapshot / "packages.json").write_text(
            json.dumps(snapshot_packages), encoding="utf-8"
        )
    return disk


def wait_for_barrier(state: Path, count: int, timeout: float = 10.0) -> None:
    """Wait until the requested number of fake SDK processes reach the test barrier."""
    deadline = time.monotonic() + timeout
    barrier = state / "barrier"
    while time.monotonic() < deadline:
        if len(list(barrier.glob("*.reached"))) >= count:
            return
        time.sleep(0.02)
    raise AssertionError(f"fake SDK barrier was not reached by {count} processes")


def release_barrier(state: Path) -> None:
    """Release fake SDK calls paused by FAKE_ANDROID_BARRIER_COMMAND."""
    barrier = state / "barrier"
    barrier.mkdir(parents=True, exist_ok=True)
    (barrier / "release").touch()


def _stop_fake_emulators(state: Path) -> None:
    """Stop only fake emulator children whose isolated state belongs to this test."""
    owned: list[psutil.Process] = []
    for process in psutil.process_iter(["cmdline"]):
        try:
            command = process.info["cmdline"]
            environment = process.environ()
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
        fake_sdk_child = (
            command
            and len(command) > 2
            and Path(command[1]).resolve() == FAKE_SDK.resolve()
            and command[2] in {"adb", "emulator"}
        )
        if fake_sdk_child and environment.get("FAKE_ANDROID_STATE") == str(state):
            owned.append(process)
    for process in owned:
        try:
            process.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    for process in owned:
        try:
            process.wait(timeout=2)
        except (psutil.NoSuchProcess, psutil.TimeoutExpired):
            try:
                process.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
