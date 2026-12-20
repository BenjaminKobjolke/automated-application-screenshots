"""Cross-process detached live sessions with a fake Android SDK."""

from __future__ import annotations

import json
import sys

import psutil
from android_fake_helpers import install_fake_android
from live_detached_helpers import (
    call,
    running,
    send,
    start,
    stop,
    wait_for_process_exit,
    write_config,
)


def test_android_cold_start_commands_reset_and_stop(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    reset_log = tmp_path / "resets.jsonl"
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("FLUTTER_FAKE_RESETS", str(reset_log))
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    shot = tmp_path / "current.png"

    start_result = start(config, folder)
    assert start_result["device"] == "emulator-5554"
    assert "start Fake_AVD emulator-5554" in (state / "calls.log").read_text()
    session = json.loads((folder / "live-session.json").read_text())
    pid = session["pid"]
    try:
        for command in (
            {"command": "read_text"},
            {"command": "tap_text", "text": "Open details"},
            {"command": "tap_key", "key": "details_button"},
            {"command": "type_text", "text": "Ada"},
            {"command": "press_key", "key": "enter"},
        ):
            assert send(folder, command)["ok"] is True
        assert send(folder, {"command": "shot", "out": str(shot)})["ok"] is True
        assert shot.exists()
        assert send(
            folder,
            {"command": "reset", "app_settings": {"demo_account_token": "recipient"}},
        )["ok"] is True
        assert json.loads(reset_log.read_text().splitlines()[-1]) == {
            "demo_account_token": "recipient"
        }
        assert send(folder, {"command": "reset"})["ok"] is True
        assert json.loads(reset_log.read_text().splitlines()[-1]) == {
            "demo_account_token": "recipient"
        }
    finally:
        stopped = stop(folder)

    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert "kill emulator-5554" in (state / "calls.log").read_text()
    assert running(state) == []
    assert not (folder / "live-session.json").exists()
    assert wait_for_process_exit(pid)


def test_android_reuses_matching_running_emulator(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    (state / "running").mkdir()
    (state / "running" / "emulator-5556").write_text("Fake_AVD", encoding="utf-8")
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    config = write_config(tmp_path)
    folder = tmp_path / "session"

    try:
        start_result = start(config, folder)
    finally:
        stopped = stop(folder)

    assert start_result["device"] == "emulator-5556"
    assert stopped.returncode == 0
    assert "start " not in (state / "calls.log").read_text()
    assert "kill " not in (state / "calls.log").read_text()
    assert running(state) == [state / "running" / "emulator-5556"]


def test_android_device_override_starts_requested_avd_and_stops_only_it(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    (state / "running").mkdir()
    (state / "running" / "emulator-5554").write_text("Other_AVD", encoding="utf-8")
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    config = write_config(tmp_path)
    folder = tmp_path / "session"

    try:
        start_result = start(config, folder, "--live-device", "tablet")
    finally:
        stopped = stop(folder)

    assert start_result["device"] == "emulator-5556"
    assert stopped.returncode == 0
    assert "start Fake_Tablet emulator-5556" in (state / "calls.log").read_text()
    assert "kill emulator-5556" in (state / "calls.log").read_text()
    assert (state / "running" / "emulator-5554").read_text() == "Other_AVD"


def test_android_system_window_uses_device_capture_and_returns_to_app(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    command_log = tmp_path / "flutter-commands.jsonl"
    monkeypatch.setenv("FLUTTER_FAKE_COMMANDS", str(command_log))
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    system_shot = tmp_path / "system.png"
    app_shot = tmp_path / "app.png"

    start(config, folder)
    try:
        (state / "foreground").write_text("com.google.android.documentsui", encoding="utf-8")
        assert send(
            folder,
            {"command": "gesture", "kind": "tap", "at": [0.25, 0.24]},
        )["ok"] is True
        assert send(folder, {"command": "tap_text", "text": "USE THIS FOLDER"})["ok"] is True
        assert send(folder, {"command": "shot", "out": str(system_shot)})["ok"] is True

        assert system_shot.read_bytes() == b"\x89PNG\r\n\x1a\n" + b"device-screencap"
        calls = (state / "calls.log").read_text(encoding="utf-8")
        assert "shell input tap" in calls
        flutter_commands = [
            json.loads(line) for line in command_log.read_text(encoding="utf-8").splitlines()
        ]
        assert not any(command.get("command") == "screenshot" for command in flutter_commands)

        (state / "foreground").write_text("com.example.app", encoding="utf-8")
        assert send(folder, {"command": "shot", "out": str(app_shot)})["ok"] is True
        assert app_shot.read_bytes() == b"fake-png"
        flutter_commands = [
            json.loads(line) for line in command_log.read_text(encoding="utf-8").splitlines()
        ]
        assert any(command.get("command") == "screenshot" for command in flutter_commands)
    finally:
        stop(folder)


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
