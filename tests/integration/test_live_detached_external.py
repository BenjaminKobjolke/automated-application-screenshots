"""Detached reconnect against an isolated fake emulator and external app."""

import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psutil
import pytest
from android_fake_helpers import FAKE_SDK, install_fake_android, release_barrier, wait_for_barrier
from live_detached_helpers import (
    FAKE_DAEMON,
    call,
    capture_command,
    running,
    send,
    wait_for_process_exit,
    write_config,
)
from live_recovery_helpers import wait_for_path

from screenshot_tool.process_tree import kill_process_tree

_EXTERNAL_APP = FAKE_DAEMON.with_name("fake_external_app.py")
_APP = {"package": "com.example.app", "pid": 4242, "uid": 10234, "start_ticks": 12345}
_ATTACH = {"command": "reattach_external", "id": "external", "package": _APP["package"], "pid": _APP["pid"]}


@pytest.fixture
def android_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    state = install_fake_android(tmp_path, monkeypatch, request)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))
    monkeypatch.delenv("TICKETS_SHARED_DRIVER_OWNER", raising=False)
    monkeypatch.delenv("TICKETS_SHARED_DRIVER_GENERATION", raising=False)
    return state


@contextmanager
def _session(tmp_path: Path, *, owned: bool = False) -> Iterator[tuple[Path, int, str, str | None]]:
    config = write_config(tmp_path)
    port = json.loads(config.read_text(encoding="utf-8"))["live"]["port"]
    folder = tmp_path / "session"
    env = os.environ | {"TICKETS_SHARED_DRIVER_OWNER": "external-owner"} if owned else None
    started = call("--config", str(config), "--live-start", str(folder), env=env, timeout=30)
    assert started.returncode == 0, started.stdout + started.stderr
    reply = json.loads(started.stdout)
    generation = reply.get("generation")
    try:
        yield folder, port, reply["device"], generation
    finally:
        stop_args = ["--live-stop", str(folder)]
        if generation is not None:
            stop_args = ["--live-stop-owned", str(folder), "--expected-generation", generation]
        stopped = call(*stop_args, env=env, timeout=25)
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr
        if owned:
            assert json.loads(stopped.stdout)["reason"] == "owned_resources_cleaned"


def _kill_flutter(folder: Path) -> int:
    data = json.loads((folder / "live-session.json").read_text(encoding="utf-8"))
    server = psutil.Process(data["pid"])
    flutter = next(
        child for child in server.children(recursive=True) if str(FAKE_DAEMON) in child.cmdline()
    )
    kill_process_tree(flutter)
    assert wait_for_process_exit(flutter.pid)
    return server.pid


def _seed_process(state: Path, serial: str, port: int | None = None) -> None:
    (state / "external-app.json").write_text(
        json.dumps({**_APP, "serial": serial, "port": port}), encoding="utf-8"
    )


@contextmanager
def _app(tmp_path: Path, port: int) -> Iterator[Path]:
    ready = tmp_path / "external.ready"
    log = tmp_path / "external.jsonl"
    env = os.environ | {"FLUTTER_FAKE_COMMANDS": str(log)}
    with capture_command([sys.executable, str(_EXTERNAL_APP), str(port), str(ready)], env=env):
        wait_for_path(ready)
        yield log


def test_attach_preserves_external_app_state(tmp_path: Path, android_state: Path) -> None:
    with _session(tmp_path) as (folder, port, serial, _generation):
        _kill_flutter(folder)
        with _app(tmp_path, port) as log:
            _seed_process(android_state, serial, port)
            calls = android_state / "calls.log"
            previous_calls = len(calls.read_text(encoding="utf-8").splitlines())
            reply = send(folder, _ATTACH)
            assert reply == {
                "ok": True, "command": "reattach_external", "id": "external",
                "result": "attached", "relaunched": False, "reset": False,
                "device": {"serial": serial, "avd": "Fake_AVD"}, "app": _APP,
            }
            assert send(folder, {"command": "tap_text", "text": "Dual-pane browsing"})["ok"]
            assert send(folder, _ATTACH)["app"] == reply["app"]
            text = send(folder, {"command": "read_text"})
            assert any(
                item["text"] == "Dual-pane browsing" and item["checked"] is True
                for item in text["entries"]
            )
            commands = [json.loads(line)["command"] for line in log.read_text().splitlines()]
            assert commands == ["list_screens", "tap_text", "list_screens", "read_text"]
            new_calls = calls.read_text(encoding="utf-8").splitlines()[previous_calls:]
            assert all(
                operation not in line
                for line in new_calls
                for operation in ("monkey", "am start", "force-stop", "WAKEUP", "dismiss-keyguard", " reverse ")
            )


def test_wrong_pid_and_connection_timeout(tmp_path: Path, android_state: Path) -> None:
    with _session(tmp_path) as (folder, _port, serial, _generation):
        _kill_flutter(folder)
        _seed_process(android_state, serial)
        mismatch = call("--live-send", str(folder), json.dumps({**_ATTACH, "pid": 1}), timeout=15)
        assert mismatch.returncode == 1
        assert json.loads(mismatch.stdout)["reason"] == "process_mismatch"
        request = json.dumps({**_ATTACH, "timeout": 1.5})
        timed_out = call("--live-send", str(folder), request, timeout=15)
        assert timed_out.returncode == 1
        assert json.loads(timed_out.stdout)["reason"] == "no_matching_app"
        lost = call("--live-send", str(folder), '{"command":"screens"}', timeout=15)
        assert lost.returncode == 1
        assert "no app connection" in json.loads(lost.stdout)["error"]


def test_stop_after_interrupted_caller(
    tmp_path: Path, android_state: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_serial = "emulator-5556"
    other = android_state / "running" / other_serial
    monkeypatch.setenv("FAKE_ANDROID_BARRIER_COMMAND", "shell pidof com.example.app")
    args = [sys.executable, str(FAKE_SDK), "emulator", "-avd", "Other_AVD", "-port", "5556"]
    with capture_command(args) as unrelated:
        wait_for_path(other)
        with _session(tmp_path) as (folder, _port, serial, _generation):
            server = _kill_flutter(folder)
            _seed_process(android_state, serial)
            request = json.dumps({**_ATTACH, "timeout": 4})
            caller = [sys.executable, "-m", "screenshot_tool.main", "--live-send", str(folder), request]
            with capture_command(caller) as waiting:
                try:
                    wait_for_barrier(android_state, 1)
                    kill_process_tree(waiting.process.pid)
                    assert waiting.process.wait(timeout=5) != 0
                    assert psutil.pid_exists(server)
                finally:
                    release_barrier(android_state)
        assert wait_for_process_exit(server)
        assert running(android_state) == [other]
        assert unrelated.process.poll() is None


def test_owned_attach_and_stop_after_flutter_exit(tmp_path: Path, android_state: Path) -> None:
    with _session(tmp_path, owned=True) as (folder, port, serial, generation):
        assert generation
        server = _kill_flutter(folder)
        with _app(tmp_path, port):
            _seed_process(android_state, serial, port)
            for owner, exit_code, field, expected in (
                ("other-owner", 4, "reason", "not_owner"),
                ("external-owner", 0, "generation", generation),
            ):
                env = os.environ | {"TICKETS_SHARED_DRIVER_OWNER": owner}
                result = call("--live-send", str(folder), json.dumps(_ATTACH), env=env, timeout=15)
                assert result.returncode == exit_code, result.stdout + result.stderr
                assert json.loads(result.stdout)[field] == expected
    assert wait_for_process_exit(server)
    assert running(android_state) == []
    assert not list((tmp_path / "reservations").glob("avd-*.json"))
