"""Cleanup behavior for failed detached Android sessions."""

from __future__ import annotations

import json
import sys

import psutil
from android_fake_helpers import install_fake_android
from live_detached_helpers import call, running, start, stop, write_config


def test_android_named_shot_reports_persistent_inactive_with_unknown_lock_and_cleans_up(
    tmp_path, monkeypatch
):
    state = install_fake_android(tmp_path, monkeypatch)
    (state / "running").mkdir()
    (state / "running" / "emulator-5556").write_text("Other_AVD", encoding="utf-8")
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("FAKE_ANDROID_PERSISTENT_INACTIVE", "1")
    monkeypatch.setenv("FAKE_ANDROID_UNKNOWN_POLICY", "1")
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    shot = tmp_path / "must-not-exist.png"

    start(config, folder)
    try:
        response = call(
            "--live-send", str(folder),
            json.dumps({"command": "shot", "screen": "home", "out": str(shot)}),
        )
        assert response.returncode == 1, response.stdout + response.stderr
        result = json.loads(response.stdout)
        assert result["ok"] is False
        error = str(result.get("error", ""))
        assert "lock state unreadable" in error
        assert "lifecycle=" in error
        assert "phase=connector capture" in error
        assert "capture attempts=" in error
        assert not shot.exists()
        assert (state / "running" / "emulator-5556").read_text(encoding="utf-8") == "Other_AVD"
        assert "exec-out screencap -p" not in (state / "calls.log").read_text(encoding="utf-8")
    finally:
        stopped = stop(folder)

    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert running(state) == [state / "running" / "emulator-5556"]


def test_android_failed_start_cleans_up_owned_emulator(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    config = write_config(tmp_path, flutter=[sys.executable, "-c", "import sys; sys.exit(1)"])
    folder = tmp_path / "session"

    try:
        result = call("--config", str(config), "--live-start", str(folder))
    finally:
        stopped = stop(folder)

    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert result.returncode == 1
    assert json.loads(result.stdout)["ok"] is False
    assert "kill emulator-5554" in (state / "calls.log").read_text()
    assert running(state) == []
    assert not (folder / "live-session.json").exists()
    assert not any(
        process.info["cmdline"]
        and "-m" in process.info["cmdline"]
        and "screenshot_tool.live_detached" in process.info["cmdline"]
        and "--serve" in process.info["cmdline"]
        and str(folder) in process.info["cmdline"]
        for process in psutil.process_iter(["cmdline"])
    )
