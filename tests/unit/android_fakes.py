"""Fake Android SDK files and subprocess results for emulator tests."""

import os
import subprocess
from pathlib import Path


def fake_sdk(root: Path, *, adb: bool = True, emulator: bool = True) -> Path:
    suffix = ".exe" if os.name == "nt" else ""
    if adb:
        adb_path = root / "platform-tools" / f"adb{suffix}"
        adb_path.parent.mkdir(parents=True, exist_ok=True)
        adb_path.touch()
    if emulator:
        emulator_path = root / "emulator" / f"emulator{suffix}"
        emulator_path.parent.mkdir(parents=True, exist_ok=True)
        emulator_path.touch()
    return root


def env_with_sdk(sdk: Path) -> dict[str, str]:
    return {"PATH": "", "ANDROID_HOME": str(sdk)}


def completed(
    stdout: str = "", returncode: int = 0, stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr=stderr)


STUB_EXIT = 97


def install_stub_sdk(monkeypatch, root: Path) -> Path:
    """Make SDK lookups deterministic: stub adb/emulator first on PATH and in both SDK roots.

    The stubs fail loudly (exit 97) if anything really runs them, so a test that is meant
    to use doubles cannot fall through to the host's SDK, and a host without an SDK resolves
    the same paths as one with it.
    """
    sdk = root / "stub-sdk"
    for folder, name in (("platform-tools", "adb"), ("emulator", "emulator")):
        program = sdk / folder / name
        program.parent.mkdir(parents=True, exist_ok=True)
        program.write_text(f"#!/bin/sh\necho 'stub {name} must not run' >&2\nexit {STUB_EXIT}\n")
        program.chmod(0o755)
    path = os.pathsep.join(
        [str(sdk / "platform-tools"), str(sdk / "emulator"), os.environ.get("PATH", "")]
    )
    monkeypatch.setenv("PATH", path)
    monkeypatch.setenv("ANDROID_HOME", str(sdk))
    monkeypatch.setenv("ANDROID_SDK_ROOT", str(sdk))
    return sdk
