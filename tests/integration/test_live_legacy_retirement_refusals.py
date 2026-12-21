"""Subprocess refusals for --live-retire-legacy-owned: no device commands, nothing removed.

Synthetic folders only; the authorized legacy folder is never read or passed.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import psutil
import pytest

from screenshot_tool import live_legacy_retirement_types as types
from tests.integration.android_fake_helpers import install_fake_android

JOURNAL = b'{"schema_version":1,"state":"error"}\n'
METADATA = b'{"port":45679,"token":"t","pid":999999,"reply_timeout":5.0}\n'


def _request(tmp_path: Path, folder: Path, **request_changes: object) -> Path:
    request = {
        "schema_version": 1, "owner": types.LEGACY_OWNER, "app_generation": types.LEGACY_GENERATION,
        "slot": types.LEGACY_SLOT, "folder": str(folder.resolve()), "avd": types.LEGACY_AVD,
        "authorization": types.LEGACY_AUTHORIZATION, **request_changes,
    }
    path = tmp_path / "retirement.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "request": request,
        "attempt_ended": True,
        "restoration": {"complete": True, "app_was_installed": None, "network_enabled": None, "rotation": None},
        "journal": {"sha256": hashlib.sha256(JOURNAL).hexdigest(), "schema_version": 1, "state": "error",
                    "upstream_handle": None, "acquired_resources": []},
        "provider_metadata_sha256": hashlib.sha256(METADATA).hexdigest(),
    }), encoding="utf-8")
    return path


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    state = install_fake_android(tmp_path, monkeypatch, request)
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", types.LEGACY_OWNER)
    folder = tmp_path / "session"
    folder.mkdir()
    (folder / "shared-session.json").write_bytes(JOURNAL)
    (folder / "live-session.json").write_bytes(METADATA)
    (folder / "unrelated.txt").write_text("keep", encoding="utf-8")
    return state


def _retire(folder: Path, request: Path) -> tuple[int, dict[str, object]]:
    result = subprocess.run(
        [sys.executable, "-m", "screenshot_tool.main", "--live-retire-legacy-owned", str(folder),
         "--retirement-request", str(request)],
        capture_output=True, text=True, timeout=60,
    )
    return result.returncode, json.loads(result.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize(
    ("case", "exit_code", "reason"),
    [
        ("synthetic_folder_not_authorized", 4, "legacy_authorization_refused"),
        ("wrong_authorization", 4, "legacy_authorization_refused"),
        ("wrong_owner", 4, "owner_mismatch"),
        ("guessed_generation", 2, "invalid_request"),
    ],
)
def test_refusals_issue_no_device_commands_and_keep_resources(
    tmp_path: Path, session: Path, monkeypatch: pytest.MonkeyPatch, case: str, exit_code: int, reason: str,
) -> None:
    folder = tmp_path / "session"
    changes: dict[str, object] = {}
    if case == "wrong_authorization":
        changes["authorization"] = "session-4170-Q9999"
    elif case == "guessed_generation":
        changes["upstream_generation"] = "c" * 32
    elif case == "wrong_owner":
        monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", "f" * 32)
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        code, reply = _retire(folder, _request(tmp_path, folder, **changes))
        assert (code, reply["ok"], reply["reason"]) == (exit_code, False, reason)
        assert psutil.Process(bystander.pid).is_running()
    finally:
        bystander.kill()
        bystander.wait(10)
    assert not (session / "calls.log").exists()
    assert (folder / "shared-session.json").read_bytes() == JOURNAL
    assert (folder / "live-session.json").read_bytes() == METADATA
    assert (folder / "unrelated.txt").read_text(encoding="utf-8") == "keep"
    assert not (tmp_path / "reservations" / "acquisitions" / "legacy-retirements").exists() or not any(
        (tmp_path / "reservations" / "acquisitions" / "legacy-retirements").glob("retirement-*.json")
    )


@pytest.mark.usefixtures("session")
def test_status_advertises_separate_versioned_retirement_capability() -> None:
    result = subprocess.run([sys.executable, "-m", "screenshot_tool.main", "--live-status"],
                            capture_output=True, text=True, timeout=60)
    capabilities = json.loads(result.stdout)["capabilities"]
    assert capabilities["legacy_owned_retirement"] == 1
    assert capabilities["owned_start_receipts"] == 1
