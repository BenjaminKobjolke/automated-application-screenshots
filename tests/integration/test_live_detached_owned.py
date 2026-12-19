"""Subprocess coverage for the owned detached-session contract."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from android_fake_helpers import install_fake_android
from live_detached_helpers import ROOT, write_config


def _owned_start(config, folder, owner):
    environment = os.environ.copy()
    environment["TICKETS_SHARED_DRIVER_OWNER"] = owner
    return subprocess.run(
        [sys.executable, "-m", "screenshot_tool.main", "--config", str(config), "--live-start", str(folder)],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=45,
    )


def test_owned_start_send_status_and_stop_owned_are_scoped(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))
    config = write_config(tmp_path)
    folder = tmp_path / "owned-session"
    owner = "integration-owner"
    environment = os.environ.copy()
    environment["TICKETS_SHARED_DRIVER_OWNER"] = owner

    started = subprocess.run(
        [sys.executable, "-m", "screenshot_tool.main", "--config", str(config), "--live-start", str(folder)],
        cwd=ROOT, env=environment, capture_output=True, text=True, timeout=45,
    )
    assert started.returncode == 0, started.stdout + started.stderr
    payload = json.loads(started.stdout)
    assert payload["owner"] == owner
    assert payload["generation"]
    try:
        wrong_owner = environment | {"TICKETS_SHARED_DRIVER_OWNER": "other-owner"}
        denied = subprocess.run(
            [sys.executable, "-m", "screenshot_tool.main", "--live-send", str(folder), '{"command":"read_text"}'],
            cwd=ROOT, env=wrong_owner, capture_output=True, text=True, timeout=20,
        )
        assert denied.returncode == 4
        assert json.loads(denied.stdout)["reason"] == "not_owner"

        sent = subprocess.run(
            [sys.executable, "-m", "screenshot_tool.main", "--live-send", str(folder), '{"command":"read_text"}'],
            cwd=ROOT, env=environment, capture_output=True, text=True, timeout=20,
        )
        assert sent.returncode == 0, sent.stdout + sent.stderr
        assert json.loads(sent.stdout)["ok"] is True

        status = subprocess.run(
            [sys.executable, "-m", "screenshot_tool.main", "--live-status", str(folder)],
            cwd=ROOT, env=environment, capture_output=True, text=True, timeout=20,
        )
        assert status.returncode == 0
        assert json.loads(status.stdout)["session"]["owner_matches"] is True

        ordinary = subprocess.run(
            [sys.executable, "-m", "screenshot_tool.main", "--config", str(config), "--live-start", str(tmp_path / "ordinary")],
            cwd=ROOT, env=environment | {"TICKETS_SHARED_DRIVER_OWNER": ""}, capture_output=True, text=True, timeout=20,
        )
        assert ordinary.returncode == 4

        unreadable = environment | {"FAKE_ANDROID_KILL_UNREADABLE_SECONDS": "2"}
        stopped = subprocess.run(
            [sys.executable, "-m", "screenshot_tool.main", "--live-stop-owned", str(folder)],
            cwd=ROOT, env=unreadable, capture_output=True, text=True, timeout=30,
        )
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr
        assert json.loads(stopped.stdout)["action"] == "stopped"
        assert json.loads(stopped.stdout)["reason"] == "owned_resources_cleaned"
        assert not list((tmp_path / "reservations").glob("avd-*.json"))
        repeated = subprocess.run(
            [sys.executable, "-m", "screenshot_tool.main", "--live-stop-owned", str(folder)],
            cwd=ROOT, env=environment, capture_output=True, text=True, timeout=20,
        )
        assert json.loads(repeated.stdout)["action"] == "noop"
    finally:
        subprocess.run(
            [sys.executable, "-m", "screenshot_tool.main", "--live-stop-owned", str(folder)],
            cwd=ROOT, env=environment, capture_output=True, text=True, timeout=30,
        )
    assert not list((state / "running").glob("*"))


def test_concurrent_owned_starts_refuse_shared_avd_without_disturbing_winner(tmp_path, monkeypatch):
    install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))
    config = write_config(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda item: _owned_start(config, tmp_path / f"session-{item}", f"owner-{item}"), range(2)))

    assert sorted(result.returncode for result in results) == [0, 4]
    winners = [json.loads(result.stdout) for result in results if result.returncode == 0]
    assert len(winners) == 1
    winner = next(tmp_path / f"session-{index}" for index, result in enumerate(results) if result.returncode == 0)
    owner = winners[0]["owner"]
    environment = os.environ.copy() | {"TICKETS_SHARED_DRIVER_OWNER": owner}
    stopped = subprocess.run(
        [sys.executable, "-m", "screenshot_tool.main", "--live-stop-owned", str(winner)],
        cwd=ROOT, env=environment, capture_output=True, text=True, timeout=30,
    )
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr


def test_stop_owned_cleans_up_after_parent_dies_before_start_reply(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))
    config = write_config(tmp_path, flutter=[sys.executable, "-c", "import time; time.sleep(60)"])
    config_data = json.loads(config.read_text(encoding="utf-8"))
    config_data["live"]["start_timeout"] = 120
    config.write_text(json.dumps(config_data), encoding="utf-8")
    folder = tmp_path / "partial-session"
    owner = "partial-start-owner"
    environment = os.environ.copy() | {"TICKETS_SHARED_DRIVER_OWNER": owner}
    parent = subprocess.Popen(
        [sys.executable, "-m", "screenshot_tool.main", "--config", str(config), "--live-start", str(folder)],
        cwd=ROOT, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        running = state / "running"
        emulator_launched = running.exists() and any(running.iterdir())
        if (folder / "live-session.json").exists() and emulator_launched:
            break
        if parent.poll() is not None:
            break
        time.sleep(0.1)
    assert parent.poll() is None, "owned start unexpectedly returned before the app reply"
    assert list((state / "running").iterdir()), "owned emulator was not launched before parent termination"
    parent.terminate()
    parent.wait(timeout=10)

    stopped = subprocess.run(
        [sys.executable, "-m", "screenshot_tool.main", "--live-stop-owned", str(folder)],
        cwd=ROOT, env=environment, capture_output=True, text=True, timeout=30,
    )

    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert json.loads(stopped.stdout)["action"] == "stopped"
    assert not list((state / "running").iterdir())
    assert not list((tmp_path / "reservations").glob("avd-*.json"))
