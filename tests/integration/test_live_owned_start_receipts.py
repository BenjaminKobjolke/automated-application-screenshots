"""Subprocess coverage for replayable owned-start evidence with a fake Android SDK."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from android_fake_helpers import install_fake_android
from live_detached_helpers import ROOT, write_config

OWNER = "receipt-owner"


def _request(tmp_path: Path, avd: str = "Fake_AVD", **changes: object) -> Path:
    data = {"schema_version": 1, "attempt_id": "attempt-1", "app_generation": "app-generation-1",
            "slot": 1, "expected_avd": avd, **changes}
    path = tmp_path / f"request-{len(list(tmp_path.glob('request-*.json')))}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _environment(owner: str = OWNER) -> dict[str, str]:
    return os.environ.copy() | {"TICKETS_SHARED_DRIVER_OWNER": owner}


def _cli(*args: str, owner: str = OWNER, timeout: int = 45) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "screenshot_tool.main", *args],
        cwd=ROOT, env=_environment(owner), capture_output=True, text=True, timeout=timeout,
    )


def _start(config: Path, folder: Path, request: Path, owner: str = OWNER) -> subprocess.CompletedProcess[str]:
    return _cli("--config", str(config), "--live-start", str(folder), "--owned-start-request", str(request), owner=owner)


def _replay(folder: Path, request: Path, owner: str = OWNER) -> subprocess.CompletedProcess[str]:
    return _cli("--live-owned-start-result", str(folder), "--owned-start-request", str(request), owner=owner)


def _launched(state: Path) -> int:
    running = state / "running"
    return len(list(running.iterdir())) if running.exists() else 0


def _isolate(tmp_path: Path, monkeypatch) -> Path:
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))
    return state


def _stop(folder: Path) -> None:
    _cli("--live-stop-owned", str(folder), timeout=30)


def test_lost_stdout_is_replayed_and_retry_never_launches_a_second_generation(tmp_path, monkeypatch):
    state = _isolate(tmp_path, monkeypatch)
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    request = _request(tmp_path)
    parent = subprocess.Popen(
        [sys.executable, "-m", "screenshot_tool.main", "--config", str(config), "--live-start", str(folder),
         "--owned-start-request", str(request)],
        cwd=ROOT, env=_environment(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    parent.stdout.close()  # the adapter loses the reply; the child's final write fails
    try:
        parent.wait(timeout=45)
        launched = _launched(state)

        replay = _replay(folder, request)
        retry = _start(config, folder, request)

        assert replay.returncode == 0, replay.stdout + replay.stderr
        evidence = json.loads(replay.stdout)
        assert evidence["ok"] is False
        assert evidence["acquisition"]["state"] == "acquired_unresolved"
        assert evidence["acquisition"]["upstream_generation"]
        assert retry.returncode == 4, retry.stdout + retry.stderr
        retried = json.loads(retry.stdout)
        assert retried["reason"] == "attempt_already_started"
        assert retried["acquisition"]["upstream_generation"] == evidence["acquisition"]["upstream_generation"]
        assert _launched(state) == launched
    finally:
        _stop(folder)
    assert not list((tmp_path / "reservations").glob("avd-*.json"))


def test_parent_interruption_leaves_unresolved_evidence_for_a_restarted_adapter(tmp_path, monkeypatch):
    state = _isolate(tmp_path, monkeypatch)
    config = write_config(tmp_path, flutter=[sys.executable, "-c", "import time; time.sleep(60)"])
    data = json.loads(config.read_text(encoding="utf-8"))
    data["live"]["start_timeout"] = 120
    config.write_text(json.dumps(data), encoding="utf-8")
    folder = tmp_path / "session"
    request = _request(tmp_path)
    parent = subprocess.Popen(
        [sys.executable, "-m", "screenshot_tool.main", "--config", str(config), "--live-start", str(folder),
         "--owned-start-request", str(request)],
        cwd=ROOT, env=_environment(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not (_launched(state) and (folder / "live-session.json").exists()):
            time.sleep(0.1)
        assert parent.poll() is None, "owned start returned before the app reply"
        parent.terminate()
        parent.wait(timeout=10)

        replay = _replay(folder, request)
        retry = _start(config, folder, request)

        evidence = json.loads(replay.stdout)["acquisition"]
        assert evidence["state"] == "acquired_unresolved"
        assert evidence["serial"] is None
        assert json.loads(retry.stdout)["acquisition"]["upstream_generation"] == evidence["upstream_generation"]
        assert _launched(state) == 1
    finally:
        _stop(folder)
    assert not list((state / "running").iterdir())


def test_simultaneous_identical_requests_share_one_generation(tmp_path, monkeypatch):
    state = _isolate(tmp_path, monkeypatch)
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    request = _request(tmp_path)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _item: _start(config, folder, request), range(2)))

        assert sorted(result.returncode for result in results) == [0, 4], [r.stdout + r.stderr for r in results]
        replies = [json.loads(result.stdout) for result in results]
        assert {reply["acquisition"]["upstream_generation"] for reply in replies} == {
            reply["generation"] for reply in replies if reply["ok"]
        }
        assert [reply.get("reason") for reply in replies if not reply["ok"]] == ["attempt_already_started"]
        assert _launched(state) == 1
    finally:
        _stop(folder)


def test_wrong_owner_sees_unknown_and_changed_request_is_refused(tmp_path, monkeypatch):
    state = _isolate(tmp_path, monkeypatch)
    config = write_config(tmp_path)
    folder = tmp_path / "session"
    request = _request(tmp_path)
    try:
        started = _start(config, folder, request)
        assert started.returncode == 0, started.stdout + started.stderr

        other_owner = _replay(folder, request, owner="other-owner")
        changed = _start(config, folder, _request(tmp_path, app_generation="app-generation-2"))

        assert other_owner.returncode == 3
        assert json.loads(other_owner.stdout)["acquisition"]["state"] == "unknown"
        assert changed.returncode == 4
        assert json.loads(changed.stdout)["reason"] == "attempt_binding_conflict"
        assert _launched(state) == 1
    finally:
        _stop(folder)


def test_failed_start_with_confirmed_cleanup_stays_failed_and_replays_release(tmp_path, monkeypatch):
    state = _isolate(tmp_path, monkeypatch)
    config = write_config(tmp_path, flutter=[sys.executable, "-c", "import sys; sys.exit(3)"])
    folder = tmp_path / "session"
    request = _request(tmp_path)

    started = _start(config, folder, request)
    replay = _replay(folder, request)

    reply = json.loads(started.stdout)
    assert started.returncode == 1, started.stdout + started.stderr
    assert reply["ok"] is False
    assert reply["cleanup"]["action"] == "stopped"
    assert reply["acquisition"]["state"] == "upstream_released"
    assert reply["acquisition"]["cleanup_scope"] == "upstream"
    # Upstream cleanup is proven, but App restoration obligations are never discharged by it.
    assert reply["acquisition"]["released"] is True
    assert reply["acquisition"]["restoration_complete"] is False
    assert reply["acquisition"]["restoration"] is None
    assert json.loads(replay.stdout)["acquisition"] == reply["acquisition"] | {"operation": "owned_start_result"}
    assert not list((tmp_path / "reservations").glob("avd-*.json"))
    assert not list((state / "running").iterdir())
