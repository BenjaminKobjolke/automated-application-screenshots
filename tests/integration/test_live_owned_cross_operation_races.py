"""Cross-operation races between owned start, owned stop and legacy retirement.

Every case uses its own reservation store, a unique synthetic AVD, a fake SDK state folder with an
owned finalizer and synthetic session folders. The authorized legacy folder is never read: the
retirement subprocess rebinds the authorized folder and AVD to synthetic values before parsing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from live_cross_operation_helpers import (
    OWNER,
    driver_env,
    held_reservations,
    isolate,
    launched_count,
    owned_request,
    owned_start,
    owned_stop,
    race_avd,
    replay_result,
    reply_of,
)
from live_detached_helpers import FAKE_DAEMON, ROOT, write_config
from live_recovery_helpers import wait_for_path

from screenshot_tool.live_reservations import ReservationState, ReservationStore


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    return isolate(tmp_path, monkeypatch, request)


def _records(tmp_path: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in (tmp_path / "reservations" / "acquisitions").glob("*.json")}


def _replace_with_junction(folder: Path, target: Path) -> None:
    target.mkdir()
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(folder), str(target)], check=True, capture_output=True)
    else:
        folder.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("replacement", ["recreated", "renamed_away", "junction"])
def test_replaced_folder_never_reuses_or_rewrites_the_original_evidence(
    tmp_path: Path, isolated: Path, replacement: str
) -> None:
    avd = race_avd()
    config = write_config(tmp_path, avd=avd, flutter=[sys.executable, "-c", "import sys; sys.exit(3)"])
    folder = tmp_path / "session"
    request = owned_request(tmp_path, avd)
    failed = owned_start(config, folder, request)
    assert reply_of(failed)["acquisition"]["state"] == "upstream_released", failed.stdout + failed.stderr
    evidence = _records(tmp_path)
    launches = (isolated / "calls.log").read_text(encoding="utf-8").count("-avd")

    if replacement == "renamed_away":
        folder.rename(tmp_path / "moved")
        folder.mkdir()
    else:
        shutil.rmtree(folder)
        if replacement == "recreated":
            folder.mkdir()
        else:
            _replace_with_junction(folder, tmp_path / "elsewhere")

    replay, retry = replay_result(folder, request), owned_start(config, folder, request)

    assert (replay.returncode, reply_of(replay)["reason"]) == (4, "folder_instance_conflict"), replay.stdout
    assert (retry.returncode, reply_of(retry)["reason"]) == (4, "folder_instance_conflict"), retry.stdout
    assert _records(tmp_path) == evidence
    assert (isolated / "calls.log").read_text(encoding="utf-8").count("-avd") == launches
    assert launched_count(isolated) == 0 and not held_reservations(tmp_path)


def _wait_for_stop_fence(store: ReservationStore, avd: str, generation: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        reservation = store.held_avd(avd)
        if reservation is not None and reservation.generation == generation:
            if reservation.state is ReservationState.STOPPING:
                return
        time.sleep(0.1)
    pytest.fail("owned stop did not fence the generation while Flutter was waiting")


def test_late_readiness_after_a_fencing_stop_is_never_reported_ready(
    tmp_path: Path, isolated: Path
) -> None:
    avd = race_avd()
    waiting = tmp_path / "flutter.waiting"
    go = tmp_path / "flutter.go"
    gated = (
        "import runpy, sys, time\nfrom pathlib import Path\n"
        f"Path({str(waiting)!r}).touch()\n"
        f"while not Path({str(go)!r}).exists():\n    time.sleep(0.05)\n"
        f"sys.path.insert(0, {str(FAKE_DAEMON.parent)!r})\n"
        f"sys.argv = [{str(FAKE_DAEMON)!r}, *sys.argv[1:]]\n"
        f"runpy.run_path({str(FAKE_DAEMON)!r}, run_name='__main__')\n"
    )
    config = write_config(tmp_path, avd=avd, flutter=[sys.executable, "-c", gated])
    data = json.loads(config.read_text(encoding="utf-8"))
    data["live"]["start_timeout"] = 60
    config.write_text(json.dumps(data), encoding="utf-8")
    folder = tmp_path / "session"
    request = owned_request(tmp_path, avd)
    starting = subprocess.Popen(
        [sys.executable, "-m", "screenshot_tool.main", "--config", str(config), "--live-start", str(folder),
         "--owned-start-request", str(request)],
        cwd=ROOT, env=driver_env(OWNER), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        wait_for_path(waiting, timeout=30)
        assert starting.poll() is None, "owned start finished before the fence"
        assert launched_count(isolated) == 1
        generation = reply_of(replay_result(folder, request))["acquisition"]["upstream_generation"]
        assert isinstance(generation, str)

        store = ReservationStore(tmp_path / "reservations")
        with ThreadPoolExecutor(max_workers=1) as pool:
            stopping = pool.submit(owned_stop, folder, generation)
            try:
                _wait_for_stop_fence(store, avd, generation)
            finally:
                go.touch()
            fenced = stopping.result()
            stdout, stderr = starting.communicate(timeout=90)
    finally:
        go.touch()
        if starting.poll() is None:
            starting.kill()
            starting.communicate(timeout=10)

    assert fenced.returncode == 0, fenced.stdout + fenced.stderr
    assert reply_of(fenced)["action"] == "stopped", fenced.stdout
    reply = json.loads(stdout.strip().splitlines()[-1])
    assert reply["ok"] is False and starting.returncode != 0, stdout + stderr
    assert reply.get("error") == "generation fenced before ready reply", reply
    assert reply["acquisition"]["upstream_generation"] == generation
    assert reply["acquisition"]["state"] in {"acquired_unresolved", "upstream_released"}
    assert reply["acquisition"]["restoration_complete"] is False
    assert reply_of(replay_result(folder, request))["acquisition"]["state"] != "unknown"
    assert launched_count(isolated) == 0 and not held_reservations(tmp_path)


def test_generation_replacement_during_locking_follows_confirmed_release_only(
    tmp_path: Path, isolated: Path
) -> None:
    avd = race_avd()
    config = write_config(tmp_path, avd=avd)
    first, second = tmp_path / "first", tmp_path / "second"
    started = owned_start(config, first, owned_request(tmp_path, avd, "attempt-a"))
    generation_a = reply_of(started)["generation"]
    assert started.returncode == 0, started.stdout + started.stderr

    early = owned_start(config, second, owned_request(tmp_path, avd, "attempt-b"))
    assert (early.returncode, reply_of(early)["acquisition"]["state"]) == (4, "no_acquisition"), early.stdout
    assert launched_count(isolated) == 1

    # Queue a release of A and a replacement start behind the lifecycle lock, then let them race.
    holder = subprocess.Popen(
        [sys.executable, "-c", "import sys, time\nfrom pathlib import Path\n"
         "from screenshot_tool.file_lock import file_lock\n"
         "with file_lock(Path(sys.argv[1]), timeout=20):\n    Path(sys.argv[2]).touch()\n    time.sleep(1.5)\n",
         str(tmp_path / "reservations" / "owned-cleanup.lock"), str(tmp_path / "held")],
        cwd=ROOT,
    )
    try:
        while not (tmp_path / "held").exists():
            time.sleep(0.02)
        with ThreadPoolExecutor(max_workers=2) as pool:
            release = pool.submit(owned_stop, first, str(generation_a))
            replacement = pool.submit(owned_start, config, second, owned_request(tmp_path, avd, "attempt-c"))
            release_result, replacement_result = release.result(), replacement.result()
    finally:
        holder.wait(timeout=30)
    assert reply_of(release_result)["ok"] is True, release_result.stdout + release_result.stderr
    replacement_reply = reply_of(replacement_result)
    if not replacement_reply["ok"]:
        # Either it won the lock before A's release was confirmed (terminal, nothing acquired) or
        # it timed out waiting for the fence (nothing recorded); neither may claim the slot.
        acquisition = replacement_reply["acquisition"]
        assert (acquisition["state"], acquisition["recorded"]) in {("no_acquisition", True), ("unknown", False)}
        retry_attempt = "attempt-c" if acquisition["state"] == "unknown" else "attempt-d"
        replacement_result = owned_start(config, second, owned_request(tmp_path, avd, retry_attempt))
        replacement_reply = reply_of(replacement_result)
    generation_b = replacement_reply["generation"]
    assert replacement_result.returncode == 0, replacement_result.stdout + replacement_result.stderr
    assert generation_b != generation_a

    try:
        stale_stop = owned_stop(first, str(generation_a))
        stale_replay = reply_of(replay_result(first, owned_request(tmp_path, avd, "attempt-a")))
        assert reply_of(stale_stop)["action"] in {"noop", "failed"}, stale_stop.stdout
        assert stale_replay["acquisition"]["upstream_generation"] == generation_a
        assert stale_replay["acquisition"]["state"] == "upstream_released"
        assert [item["generation"] for item in held_reservations(tmp_path)] == [generation_b]
        assert launched_count(isolated) == 1
    finally:
        owned_stop(second, str(generation_b))
    assert launched_count(isolated) == 0 and not held_reservations(tmp_path)

