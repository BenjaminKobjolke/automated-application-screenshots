"""Subprocess coverage for the owned detached-session contract."""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import psutil
import pytest
from android_fake_helpers import install_fake_android
from live_detached_helpers import (
    call,
    capture_command,
    running,
    wait_for_process_exit,
    write_config,
)
from live_recovery_helpers import wait_for_path

from screenshot_tool.live_reservations import ReservationStore

_RECORD_CALLER_PID = """
import os
import sys
from pathlib import Path

from screenshot_tool.main import main

Path(sys.argv.pop(1)).write_text(str(os.getpid()), encoding="utf-8")
raise SystemExit(main())
"""


def _owned_start(config, folder, owner):
    environment = os.environ.copy()
    environment["TICKETS_SHARED_DRIVER_OWNER"] = owner
    return call("--config", str(config), "--live-start", str(folder), env=environment, timeout=45)


def test_owned_start_send_status_and_stop_owned_are_scoped(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))
    config = write_config(tmp_path)
    folder = tmp_path / "owned-session"
    owner = "integration-owner"
    environment = os.environ.copy()
    environment["TICKETS_SHARED_DRIVER_OWNER"] = owner

    started = call(
        "--config",
        str(config),
        "--live-start",
        str(folder),
        env=environment,
        timeout=45,
    )
    assert started.returncode == 0, started.stdout + started.stderr
    payload = json.loads(started.stdout)
    assert payload["owner"] == owner
    assert payload["generation"]
    try:
        reservation_file = next((tmp_path / "reservations").glob("avd-*.json"))
        reservation = json.loads(reservation_file.read_text(encoding="utf-8"))
        session_file = json.loads((folder / "live-session.json").read_text(encoding="utf-8"))
        assert reservation["server"]["pid"] == session_file["pid"]
        wrong_owner = environment | {"TICKETS_SHARED_DRIVER_OWNER": "other-owner"}
        denied = call(
            "--live-send",
            str(folder),
            '{"command":"read_text"}',
            env=wrong_owner,
            timeout=20,
        )
        assert denied.returncode == 4
        assert json.loads(denied.stdout)["reason"] == "not_owner"

        sent = call(
            "--live-send",
            str(folder),
            '{"command":"read_text"}',
            env=environment,
            timeout=20,
        )
        assert sent.returncode == 0, sent.stdout + sent.stderr
        assert json.loads(sent.stdout)["ok"] is True

        status = call("--live-status", str(folder), env=environment, timeout=20)
        assert status.returncode == 0
        assert json.loads(status.stdout)["session"]["owner_matches"] is True

        ordinary = call(
            "--config",
            str(config),
            "--live-start",
            str(tmp_path / "ordinary"),
            env=environment | {"TICKETS_SHARED_DRIVER_OWNER": ""},
            timeout=20,
        )
        assert ordinary.returncode == 4

        unreadable = environment | {"FAKE_ANDROID_KILL_UNREADABLE_SECONDS": "2"}
        stopped = call("--live-stop-owned", str(folder), env=unreadable, timeout=30)
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr
        assert json.loads(stopped.stdout)["action"] == "stopped"
        assert json.loads(stopped.stdout)["reason"] == "owned_resources_cleaned"
        assert not (folder / "live-session.json").exists()
        assert not list((tmp_path / "reservations").glob("avd-*.json"))
        repeated = call("--live-stop-owned", str(folder), env=environment, timeout=20)
        assert json.loads(repeated.stdout)["action"] == "noop"
    finally:
        call("--live-stop-owned", str(folder), env=environment, timeout=30)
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
    stopped = call("--live-stop-owned", str(winner), env=environment, timeout=30)
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr


def test_two_owned_sessions_stop_independently_in_reverse_order(tmp_path, monkeypatch):
    state = install_fake_android(tmp_path, monkeypatch)
    monkeypatch.setenv("FLUTTER_FAKE_CONTROL", str(tmp_path / "control"))
    reservations = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(reservations))
    private_temp = tmp_path / "private-temp"
    private_temp.mkdir()
    monkeypatch.setenv("TEMP", str(private_temp))
    monkeypatch.setenv("TMP", str(private_temp))
    owner = "two-session-owner"
    environment = os.environ.copy() | {"TICKETS_SHARED_DRIVER_OWNER": owner}
    sessions = []

    try:
        for index, avd in enumerate(("Fake_AVD_First", "Fake_AVD_Second")):
            config_root = tmp_path / f"config-{index}"
            config_root.mkdir()
            config = write_config(config_root, avd=avd)
            folder = tmp_path / f"session-{index}"
            started = call(
                "--config",
                str(config),
                "--live-start",
                str(folder),
                env=environment,
                timeout=45,
            )
            assert started.returncode == 0, started.stdout + started.stderr
            reply = json.loads(started.stdout)
            assert reply["owner"] == owner
            assert reply["generation"]
            sessions.append((folder, reply["generation"], avd))

        for folder, _generation, avd in sessions:
            status = call("--live-status", str(folder), env=environment, timeout=20)
            assert status.returncode == 0, status.stdout + status.stderr
            assert json.loads(status.stdout)["session"]["kind"] == "owned"
            claim = next(
                json.loads(path.read_text(encoding="utf-8"))
                for path in reservations.glob("avd-*.json")
                if json.loads(path.read_text(encoding="utf-8"))["avd"] == avd
            )
            assert claim["generation"] == next(item[1] for item in sessions if item[2] == avd)

        for folder, generation, avd in reversed(sessions):
            claim_path = next(
                path for path in reservations.glob("avd-*.json")
                if json.loads(path.read_text(encoding="utf-8"))["avd"] == avd
            )
            server_pid = json.loads(claim_path.read_text(encoding="utf-8"))["server"]["pid"]
            stopped = call(
                "--live-stop-owned",
                str(folder),
                "--expected-generation",
                generation,
                env=environment,
                timeout=30,
            )
            assert stopped.returncode == 0, stopped.stdout + stopped.stderr
            result = json.loads(stopped.stdout)
            assert (result["action"], result["reason"]) == ("stopped", "owned_resources_cleaned")
            assert wait_for_process_exit(server_pid)
            assert not (folder / "live-session.json").exists()
            status = call("--live-status", str(folder), env=environment, timeout=20)
            assert status.returncode == 0, status.stdout + status.stderr
            assert json.loads(status.stdout)["session"]["kind"] == "absent"
            remaining = [json.loads(path.read_text(encoding="utf-8")) for path in reservations.glob("avd-*.json")]
            assert all(claim["avd"] != avd for claim in remaining)
            if folder == sessions[1][0]:
                assert (sessions[0][0] / "live-session.json").exists()
                assert any(claim["avd"] == sessions[0][2] for claim in remaining)
    finally:
        for folder, generation, _avd in reversed(sessions):
            call(
                "--live-stop-owned",
                str(folder),
                "--expected-generation",
                generation,
                env=environment,
                timeout=30,
            )

    assert not list(reservations.glob("avd-*.json"))
    assert not list((state / "running").glob("*"))


def _wait_for_owned_emulator(state: Path, store: ReservationStore, avd: str) -> psutil.Process:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        reservation = store.held_avd(avd)
        markers = running(state)
        if reservation is not None and reservation.emulator is not None and markers:
            try:
                marker = json.loads(markers[0].read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                # The fake emulator can still be writing its start marker.
                time.sleep(0.1)
                continue
            assert marker["avd"] == avd
            return psutil.Process(marker["pid"])
        time.sleep(0.1)
    raise AssertionError(f"owned emulator {avd} was not launched and recorded")


def test_stop_owned_cleans_up_after_parent_dies_before_start_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    state = install_fake_android(tmp_path, monkeypatch, request)
    store = ReservationStore(tmp_path / "reservations")
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(store.directory))
    avd = f"Partial_Start_{uuid4().hex}"
    config = write_config(
        tmp_path, avd=avd, flutter=[sys.executable, "-c", "import time; time.sleep(60)"]
    )
    config_data = json.loads(config.read_text(encoding="utf-8"))
    config_data["live"]["start_timeout"] = 120
    config.write_text(json.dumps(config_data), encoding="utf-8")
    folder = tmp_path / "partial-session"
    environment = os.environ.copy() | {"TICKETS_SHARED_DRIVER_OWNER": "partial-start-owner"}
    caller_pid = tmp_path / "caller.pid"
    session_file = folder / "live-session.json"
    args = [
        sys.executable,
        "-c",
        _RECORD_CALLER_PID,
        str(caller_pid),
        "--config",
        str(config),
        "--live-start",
        str(folder),
    ]
    with capture_command(args, env=environment) as parent:
        try:
            wait_for_path(session_file, timeout=15)
            server = psutil.Process(json.loads(session_file.read_text(encoding="utf-8"))["pid"])
            emulator = _wait_for_owned_emulator(state, store, avd)
            assert parent.process.poll() is None, "owned start returned before caller termination"
            # The Windows venv launcher can exit without terminating the actual caller.
            caller = psutil.Process(int(caller_pid.read_text(encoding="utf-8")))
            caller.kill()
            started = parent.result(timeout=10)
            assert started.returncode != 0 and not started.stdout
            assert server.is_running() and emulator.is_running()
        finally:
            stopped = call("--live-stop-owned", str(folder), env=environment, timeout=30)

    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert json.loads(stopped.stdout)["action"] == "stopped"
    # A process killed before ADB registration cannot remove its fake SDK marker.
    emulator.wait(timeout=10)
    server.wait(timeout=10)
    assert not session_file.exists()
    assert store.held_avd(avd) is None
