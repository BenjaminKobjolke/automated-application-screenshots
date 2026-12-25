"""Race between an owned start and legacy retirement of the same synthetic session folder.

The authorized legacy folder is never read: the retirement subprocess rebinds the authorized folder
and AVD to synthetic values before parsing.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
import pytest
from live_cross_operation_helpers import (
    driver_env,
    held_reservations,
    isolate,
    launched_count,
    owned_request,
    owned_start,
    owned_stop,
    race_avd,
    reply_of,
)
from live_detached_helpers import ROOT, write_config
from unused_ports import _automatic_tcp_ranges, checked_unused_port_pair

from screenshot_tool import live_legacy_retirement_types as legacy

JOURNAL = b'{"schema_version":1,"state":"error"}\n'
# Rebinds only the authorized folder and AVD; owner, generation, slot and authorization stay real.
_LEGACY_HARNESS = (
    "import os, sys\n"
    "from screenshot_tool import live_legacy_retirement_types as types\n"
    "types.LEGACY_FOLDER = os.environ['RACE_LEGACY_FOLDER']\n"
    "types.LEGACY_AVD = os.environ['RACE_LEGACY_AVD']\n"
    "from screenshot_tool.main import main\n"
    "sys.exit(main())\n"
)


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    return isolate(tmp_path, monkeypatch, request)


def _legacy_folder(tmp_path: Path) -> tuple[Path, bytes]:
    folder = tmp_path / "legacy-session"
    folder.mkdir()
    # Retirement probes the recorded port and its successor, so both need to stay unused.
    port = checked_unused_port_pair()
    metadata = json.dumps({"port": port, "token": "t", "pid": 999_999, "reply_timeout": 5.0})
    (folder / "shared-session.json").write_bytes(JOURNAL)
    (folder / "live-session.json").write_text(metadata + "\n", encoding="utf-8")
    (folder / "unrelated.txt").write_text("keep", encoding="utf-8")
    return folder, (folder / "live-session.json").read_bytes()


def _retirement_request(tmp_path: Path, folder: Path, avd: str, metadata: bytes) -> Path:
    path = tmp_path / "retirement.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "request": {"schema_version": 1, "owner": legacy.LEGACY_OWNER, "app_generation": legacy.LEGACY_GENERATION,
                    "slot": legacy.LEGACY_SLOT, "folder": str(folder.resolve()), "avd": avd,
                    "authorization": legacy.LEGACY_AUTHORIZATION},
        "attempt_ended": True,
        "restoration": {"complete": True, "app_was_installed": None, "network_enabled": None, "rotation": None},
        "journal": {"sha256": hashlib.sha256(JOURNAL).hexdigest(), "schema_version": 1, "state": "error",
                    "upstream_handle": None, "acquired_resources": []},
        "provider_metadata_sha256": hashlib.sha256(metadata).hexdigest(),
    }), encoding="utf-8")
    return path


def _retire(folder: Path, request: Path, avd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", _LEGACY_HARNESS, "--live-retire-legacy-owned", str(folder),
         "--retirement-request", str(request)],
        cwd=ROOT, env=driver_env(legacy.LEGACY_OWNER, RACE_LEGACY_FOLDER=str(folder.resolve()), RACE_LEGACY_AVD=avd),
        capture_output=True, text=True, timeout=60,
    )


def test_stale_metadata_ports_are_outside_automatic_tcp_ranges(tmp_path: Path) -> None:
    folder, _ = _legacy_folder(tmp_path)
    port = json.loads((folder / "live-session.json").read_bytes())["port"]

    assert 1024 <= port < 65535
    for automatic_ports in _automatic_tcp_ranges():
        assert port not in automatic_ports
        assert port + 1 not in automatic_ports


def test_concurrent_start_and_legacy_retirement_never_retire_a_live_session(
    tmp_path: Path, isolated: Path
) -> None:
    avd = race_avd()
    config = write_config(tmp_path, avd=avd)
    folder, stale_metadata = _legacy_folder(tmp_path)
    retirement = _retirement_request(tmp_path, folder, avd, stale_metadata)
    start_request = owned_request(tmp_path, avd)
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    generation = None
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            retiring = pool.submit(_retire, folder, retirement, avd)
            starting = pool.submit(owned_start, config, folder, start_request, legacy.LEGACY_OWNER)
            retired, started = reply_of(retiring.result()), reply_of(starting.result())

        if started["ok"]:
            generation = started["generation"]
            # The start only got the folder after the stale metadata was retired.
            assert retired["ok"] is True, retired
            assert (folder / "live-session.json").read_bytes() != stale_metadata
        else:
            assert started["reason"] in {"folder_in_use", "reserved"}, started
            assert started["acquisition"]["state"] == "no_acquisition"
            if retired["ok"]:
                assert not (folder / "live-session.json").exists()
            else:
                assert (folder / "live-session.json").read_bytes() == stale_metadata
                retry = _retire(folder, retirement, avd)
                assert reply_of(retry)["ok"] is True, retry.stdout + retry.stderr
            # A new acquisition follows the confirmed retirement, under a new attempt.
            follow_up = owned_start(config, folder, owned_request(tmp_path, avd, "attempt-2"), legacy.LEGACY_OWNER)
            assert follow_up.returncode == 0, follow_up.stdout + follow_up.stderr
            generation = reply_of(follow_up)["generation"]
        live_metadata = (folder / "live-session.json").read_bytes()

        stale = _retire(folder, retirement, avd)

        # The retired receipt is stale evidence now: it must not retire the live replacement.
        assert (stale.returncode, reply_of(stale)["ok"]) == (4, False), stale.stdout + stale.stderr
        assert (folder / "live-session.json").read_bytes() == live_metadata
        assert [item["generation"] for item in held_reservations(tmp_path)] == [generation]
        assert launched_count(isolated) == 1
        assert psutil.Process(bystander.pid).is_running()
    finally:
        bystander.kill()
        bystander.wait(10)
        if generation is not None:
            owned_stop(folder, str(generation), owner=legacy.LEGACY_OWNER)
    assert (folder / "shared-session.json").read_bytes() == JOURNAL
    assert (folder / "unrelated.txt").read_text(encoding="utf-8") == "keep"
    assert launched_count(isolated) == 0 and not held_reservations(tmp_path)
