"""A batch wipes app data, so it must only ever touch the one intended, unused simulator."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from fake_simctl import PRO_UDID, RUNTIME, device
from ios_media_helpers import Harness, profile_data

from screenshot_tool.ios_media_capture import MediaBatch
from screenshot_tool.ios_media_device import status_bar_instant
from screenshot_tool.ios_media_ownership import SimulatorLock
from screenshot_tool.ios_simulator import SimulatorInventory
from screenshot_tool.live_types import LiveError

SMOKE_UDID = "4D26613B-3A9D-4E17-BF98-DD2BCB8D8053"
OTHER_UDID = "11111111-2222-3333-4444-555555555555"


def _uninstalls(harness: Harness) -> list[list[str]]:
    return harness.calls("uninstall")


def _with_devices(harness: Harness, *devices: dict) -> None:
    harness.simctl.devices = {RUNTIME: list(devices)}


def test_the_updaters_smoke_simulator_is_refused_even_by_udid(tmp_path: Path):
    data = profile_data(devices={"APP_IPHONE_61": {"simulator": SMOKE_UDID}})
    harness = Harness(tmp_path, data)
    _with_devices(harness, device(SMOKE_UDID, "GoRabbits Smoke iPhone 17 Pro", "Booted"))

    result = harness.batch().capture(harness.out)

    assert "not dedicated to media" in result.record.failures[0]
    assert _uninstalls(harness) == [] and harness.calls("shutdown") == []


def test_duplicate_names_are_refused_before_anything_is_uninstalled(tmp_path: Path):
    harness = Harness(tmp_path)
    _with_devices(harness, device(PRO_UDID, "Media Pro"), device(OTHER_UDID, "Media Pro"))

    result = harness.batch().capture(harness.out)

    assert "2 simulators are named" in result.record.failures[0]
    assert _uninstalls(harness) == []


def test_a_prefix_matching_simulator_of_another_model_is_refused(tmp_path: Path):
    data = profile_data(
        devices={"APP_IPHONE_61": {"simulator": "Media Pro", "device_type": "iPad-Pro"}}
    )
    harness = Harness(tmp_path, data)

    result = harness.batch().capture(harness.out)

    assert "not the profile's iPad-Pro" in result.record.failures[0]
    assert _uninstalls(harness) == []


def test_a_simulator_with_another_ios_version_is_refused(tmp_path: Path):
    data = profile_data(devices={"APP_IPHONE_61": {"simulator": "Media Pro", "runtime": "18.0"}})
    harness = Harness(tmp_path, data)

    result = harness.batch().capture(harness.out)

    assert "runs iOS 26.3, not the profile's 18.0" in result.record.failures[0]
    assert _uninstalls(harness) == []


def test_a_simulator_in_use_by_another_run_is_refused(tmp_path: Path):
    harness = Harness(tmp_path)
    with SimulatorLock(PRO_UDID, "another media run"):
        result = harness.batch().capture(harness.out)

    assert "in use by another media run" in result.record.failures[0]
    assert "another media run" in result.record.failures[0]
    assert _uninstalls(harness) == [] and harness.calls("boot") == []


@pytest.mark.parametrize("leftover", [None, b"\0pid 1: a much longer purpose than the new one\n"])
def test_the_refusal_names_only_the_current_holder(tmp_path: Path, leftover: bytes | None):
    if leftover is not None:
        (tmp_path / f"{PRO_UDID}.lock").write_bytes(leftover)

    with SimulatorLock(PRO_UDID, "short", tmp_path), pytest.raises(LiveError) as refusal:
        SimulatorLock(PRO_UDID, "second", tmp_path).acquire()

    assert f"(pid {os.getpid()}: short)" in str(refusal.value)


def test_a_lock_left_by_a_killed_process_does_not_block(tmp_path: Path):
    harness = Harness(tmp_path)
    # A child takes the lock and dies without releasing it; its lock file stays behind.
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os\n"
            "from screenshot_tool.ios_media_ownership import SimulatorLock\n"
            f"lock = SimulatorLock({PRO_UDID!r}, 'killed run')\n"
            "lock.acquire()\n"
            "os._exit(9)",
        ],
        env={**os.environ},
        check=False,
    )
    assert child.returncode == 9
    assert (Path(os.environ["SCREENSHOT_TOOL_SIMULATOR_LOCKS"]) / f"{PRO_UDID}.lock").exists()

    result = harness.batch().capture(harness.out)

    assert result.complete


def test_an_interrupted_capture_releases_the_lock_and_restores_the_simulator(tmp_path: Path):
    harness = Harness(tmp_path)
    before = dict(harness.simctl.global_defaults)

    def interrupt(_call: list[str]) -> tuple[int, str, str]:
        raise KeyboardInterrupt

    harness.simctl.handlers["install"] = interrupt
    with pytest.raises(KeyboardInterrupt):
        harness.batch().capture(harness.out)

    assert harness.simctl.global_defaults == before
    assert harness.calls("status_bar")[-1] == ["status_bar", PRO_UDID, "clear"]
    assert harness.simctl.calls[-1] == ["shutdown", PRO_UDID]
    with SimulatorLock(PRO_UDID, "next run"):
        pass


def test_an_occupied_port_is_refused_before_any_simulator_is_touched(tmp_path: Path):
    harness = Harness(tmp_path)
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen()
    port = blocker.getsockname()[1]
    try:
        batch = MediaBatch(
            harness.profile(),
            SimulatorInventory(harness.simctl),
            lambda _port: __import__("screenshot_tool.demo_server").demo_server.DemoServer(
                port=port
            ),
        )
        with pytest.raises(LiveError, match="is not free"):
            batch.capture(harness.out)
    finally:
        blocker.close()
    assert harness.simctl.calls == []


def test_an_app_bundle_with_another_bundle_id_is_refused(tmp_path: Path):
    data = profile_data()
    data["app"]["bundle_id"] = "com.example.other"
    harness = Harness(tmp_path, data)

    with pytest.raises(LiveError, match="the profile manages com.example.other"):
        harness.batch().capture(harness.out)
    assert harness.simctl.calls == []


def test_an_already_running_simulator_keeps_running_with_its_own_locale(tmp_path: Path):
    harness = Harness(tmp_path)
    _with_devices(harness, device(PRO_UDID, "Media Pro", "Booted"))
    before = dict(harness.simctl.global_defaults)

    result = harness.batch().capture(harness.out)

    assert result.complete
    assert harness.simctl.global_defaults == before
    assert harness.simctl.calls[-1][:2] == ["bootstatus", PRO_UDID]  # rebooted, not shut down


def test_each_locale_switches_the_system_language_and_region(tmp_path: Path):
    harness = Harness(tmp_path)
    seen: list[tuple[object, object]] = []
    original = harness.simctl.handlers["launch"]

    def launch(call: list[str]) -> tuple[int, str, str]:
        defaults = harness.simctl.global_defaults
        seen.append((defaults["AppleLanguages"], defaults["AppleLocale"]))
        return original(call)

    harness.simctl.handlers["launch"] = launch
    harness.batch().capture(harness.out)

    assert seen == [(["en-US"], "en_US"), (["de-DE"], "de_DE")]


def test_status_bar_shows_the_profile_time_today_in_the_host_time_zone():
    value = status_bar_instant("9:41", date(2026, 12, 18))
    assert value.endswith(".000Z") and value.startswith("2026-12-1")
    with pytest.raises(Exception, match="9:41"):
        status_bar_instant("nine", date(2026, 12, 18))


def test_resume_on_another_day_is_refused(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.hidden = {"Heute"}
    first = MediaBatch(
        harness.profile(),
        SimulatorInventory(harness.simctl),
        harness._server,
        lambda: date(2026, 12, 18),
    ).capture(harness.out)
    harness.hidden = set()
    later = MediaBatch(
        harness.profile(),
        SimulatorInventory(harness.simctl),
        harness._server,
        lambda: date(2026, 12, 19),
    )

    with pytest.raises(LiveError, match="status_bar"):
        later.capture(harness.out, resume_run_id=first.record.run_id)


def test_resume_on_another_runtime_build_is_refused(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.hidden = {"Heute"}
    first = harness.batch().capture(harness.out)
    harness.hidden = set()
    original = harness.simctl.answer_default

    def newer_runtime(call: list[str]) -> tuple[int, str, str]:
        code, out, err = original(call)
        return code, out.replace("23D8133", "23D9999"), err

    harness.simctl.handlers["list"] = newer_runtime
    resumed = harness.batch().capture(harness.out, resume_run_id=first.record.run_id)

    assert any("runtime_build" in failure for failure in resumed.record.failures)
    assert len(harness.calls("uninstall")) == 2  # only the first run's two locales


def test_run_records_the_environment(tmp_path: Path):
    harness = Harness(tmp_path)
    result = harness.batch().capture(harness.out)

    environment = result.record.environment
    assert environment["xcode"] and environment["tool_revision"]
    assert environment["content_size"] == "large"
    assert environment["status_bar"]["time"] == "9:41"
    assert result.record.devices["APP_IPHONE_61"]["runtime_build"] == "26.3.1 (23D8133)"
    assert result.record.devices["APP_IPHONE_61"]["device_type"] == "iPhone-17-Pro"
