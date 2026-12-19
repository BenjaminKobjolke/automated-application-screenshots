"""Guard batch files offered as Tickets Watcher commands."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
BATCH_FILES = sorted(
    path
    for path in TOOLS_DIR.iterdir()
    if path.suffix.lower() in {".bat", ".cmd"} and not path.name.startswith(".")
)


@pytest.mark.parametrize("batch_file", BATCH_FILES, ids=lambda path: path.name)
def test_batch_file_finishes_without_input_and_returns_status(batch_file: Path) -> None:
    lines = batch_file.read_text(encoding="utf-8").splitlines()
    assert not any(re.match(r"^\s*pause\b", line, re.IGNORECASE) for line in lines)
    assert (
        next(line for line in reversed(lines) if line.strip()).strip().lower().startswith("exit /b")
    )


def test_start_emulator_never_blocks_the_calling_shell() -> None:
    content = (TOOLS_DIR / "start_emulator.bat").read_text(encoding="utf-8")

    assert "emulator_start_cli" in content
    assert "uv run --no-sync python -m" in content
    assert not re.search(r"^\s*start ", content, re.IGNORECASE | re.MULTILINE)


def test_start_emulator_cold_boots_without_crash_dialog_on_an_optional_port() -> None:
    content = (TOOLS_DIR / "start_emulator.bat").read_text(encoding="utf-8")

    assert "emulator_start_cli" in content
    assert "%*" in content


def test_standalone_adapter_validates_exact_avd_and_keeps_caller_arguments(monkeypatch) -> None:
    from screenshot_tool import emulator_start_cli

    launches = []

    class Listed:
        returncode = 0
        stdout = "Known_Avd\nKnown_Avd_Second\n"

    monkeypatch.setattr(emulator_start_cli.subprocess, "run", lambda *a, **k: Listed())
    monkeypatch.setattr(emulator_start_cli, "find_sdk_program", lambda *args: "fake-sdk/emulator")
    monkeypatch.setattr(
        emulator_start_cli,
        "launch_emulator",
        lambda runner, command, environ, **kwargs: launches.append((list(command), kwargs)),
    )
    env = {"PATH": "fake-sdk", "EMULATOR_EXTRA_ARGS": "-wipe-data"}

    assert emulator_start_cli.main(["Known_Avd", "5556"], env) == 0
    command, kwargs = launches[0]
    assert command[1:] == [
        "-avd", "Known_Avd", "-no-snapshot-load", "-no-snapshot-save",
        "-crash-report-mode", "disabled", "-port", "5556", "-wipe-data",
    ]
    assert kwargs["stdout"] == emulator_start_cli.subprocess.DEVNULL
    assert kwargs["stderr"] == emulator_start_cli.subprocess.DEVNULL
    assert emulator_start_cli.main(["Known"], env) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="runs a batch file")
def test_start_emulator_refuses_a_partial_avd_name(tmp_path: Path) -> None:
    # The fake comes first on PATH, so the real emulator is never called.
    (tmp_path / "emulator.bat").write_text(
        "@echo off\necho Known_Avd\necho Known_Avd_Second\n", encoding="utf-8"
    )
    result = subprocess.run(
        ["cmd", "/c", str(TOOLS_DIR / "start_emulator.bat"), "Known"],
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        timeout=60,
    )

    assert result.returncode == 1
    assert "ERROR: no AVD named Known" in result.stdout


# Read, never run: a broken reset would stop or wipe a real emulator on this computer.
def test_reset_emulator_stops_only_the_named_avd_before_wiping() -> None:
    content = (TOOLS_DIR / "reset_emulator.bat").read_text(encoding="utf-8")

    assert "emu kill" not in content
    name_check = content.index('if "%~1"==""')
    stop = content.index('stop_emulator.bat" %1')
    wipe = content.index("EMULATOR_EXTRA_ARGS=-wipe-data")
    assert name_check < stop < wipe
    assert 'start_emulator.bat" %1 %2' in content
