"""Named Android screenshot recovery in detached sessions with the fake SDK."""

from __future__ import annotations

import json

from android_fake_helpers import install_fake_android
from live_detached_helpers import call, send, start, stop, write_config


def test_android_named_shot_restores_app_after_screen_listing_and_focus_loss(
    tmp_path, monkeypatch
):
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    command_log = tmp_path / "flutter-commands.jsonl"
    monkeypatch.setenv("FLUTTER_FAKE_COMMANDS", str(command_log))
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    shot = tmp_path / "home.png"

    start(config, folder)
    try:
        assert send(folder, {"command": "screens"})["ok"] is True
        (state / "foreground").write_text("com.android.launcher3", encoding="utf-8")

        assert send(folder, {"command": "shot", "screen": "home", "out": str(shot)})[
            "ok"
        ] is True

        assert shot.read_bytes() == b"fake-png"
        calls = (state / "calls.log").read_text(encoding="utf-8")
        assert "shell monkey -p com.example.app 1" in calls
        assert (state / "foreground").read_text(encoding="utf-8") == "com.example.app"
        flutter_commands = [
            json.loads(line) for line in command_log.read_text(encoding="utf-8").splitlines()
        ]
        command_names = [command["command"] for command in flutter_commands]
        assert command_names.index("list_screens") < command_names.index("navigate")
        assert "screenshot" in command_names
    finally:
        stop(folder)


def test_android_named_shot_recovers_from_sleeping_keyguard(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    shot = tmp_path / "recovered.png"

    start(config, folder)
    try:
        assert send(folder, {"command": "screens"})["ok"] is True
        (state / "keyguard").touch()
        (state / "asleep").touch()

        result = send(folder, {"command": "shot", "screen": "home", "out": str(shot)})

        assert result["ok"] is True
        assert shot.read_bytes() == b"fake-png"
        calls = (state / "calls.log").read_text(encoding="utf-8")
        assert "shell input keyevent KEYCODE_WAKEUP" in calls
        assert "shell wm dismiss-keyguard" in calls
        assert "shell monkey -p com.example.app 1" in calls
        assert not (state / "keyguard").exists()
        assert not (state / "asleep").exists()
    finally:
        stop(folder)


def test_android_named_shot_reports_persistent_keyguard_without_device_png(
    tmp_path, monkeypatch
):
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("FAKE_ANDROID_PERSISTENT_LOCK", "1")
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    shot = tmp_path / "must-not-exist.png"

    start(config, folder)
    try:
        (state / "keyguard").touch()
        calls_before_shot = (state / "calls.log").read_text(encoding="utf-8")
        dismissals_before_shot = calls_before_shot.count("shell wm dismiss-keyguard")
        response = call(
            "--live-send",
            str(folder),
            json.dumps({"command": "shot", "screen": "home", "out": str(shot)}),
        )

        assert response.returncode == 1, response.stdout + response.stderr
        result = json.loads(response.stdout)
        assert result["ok"] is False
        assert "keyguard remains showing" in str(result.get("error", "")).casefold()
        assert "connected package=com.example.app" in str(result.get("error", ""))
        assert not shot.exists()
        calls = (state / "calls.log").read_text(encoding="utf-8")
        assert calls.count("shell wm dismiss-keyguard") - dismissals_before_shot <= 1
        assert "exec-out screencap -p" not in calls
    finally:
        stop(folder)


def test_android_named_shot_waits_for_delayed_connector_readiness_and_preserves_unrelated_device(
    tmp_path, monkeypatch
):
    state = install_fake_android(tmp_path, monkeypatch)
    (state / "running").mkdir()
    (state / "running" / "emulator-5556").write_text("Other_AVD", encoding="utf-8")
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("FAKE_ANDROID_INACTIVE_SCREENSHOTS", "3")
    monkeypatch.setenv("FLUTTER_FAKE_COMMANDS", str(tmp_path / "flutter-commands.jsonl"))
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    shot = tmp_path / "ready.png"

    start_result = start(config, folder)
    try:
        (state / "foreground").write_text("com.example.app", encoding="utf-8")
        calls_before_shot = (state / "calls.log").read_text(encoding="utf-8")
        result = send(folder, {"command": "shot", "screen": "home", "out": str(shot)})
        assert result["ok"] is True, result
        assert shot.read_bytes() == b"fake-png"
        calls = (state / "calls.log").read_text(encoding="utf-8")
        assert calls.count("shell input keyevent KEYCODE_WAKEUP") - calls_before_shot.count(
            "shell input keyevent KEYCODE_WAKEUP"
        ) <= 1
        assert calls.count("shell wm dismiss-keyguard") - calls_before_shot.count(
            "shell wm dismiss-keyguard"
        ) <= 1
        assert calls.count("shell monkey -p com.example.app 1") - calls_before_shot.count(
            "shell monkey -p com.example.app 1"
        ) <= 1
        assert (state / "running" / "emulator-5556").read_text(encoding="utf-8") == "Other_AVD"
    finally:
        stopped = stop(folder)

    assert start_result["device"] == "emulator-5554"
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
