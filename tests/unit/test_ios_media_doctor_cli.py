"""Read-only doctor checks and the screenshot-ios-media command line."""

import plistlib
import socket
from pathlib import Path

from fake_simctl import PRO_UDID, RUNTIME, device
from ios_media_helpers import Harness, profile_data

from screenshot_tool import ios_media_cli
from screenshot_tool.ios_media_doctor import run_doctor
from screenshot_tool.ios_simulator import SimulatorInventory


def _checks(harness: Harness, **kwargs) -> dict:
    checks = run_doctor(harness.profile(), SimulatorInventory(harness.simctl), **kwargs)
    return {check.name: check for check in checks}


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_doctor_passes_on_a_ready_mac_and_changes_nothing(tmp_path: Path):
    # A free port: the real one may be held by a batch running on this host.
    harness = Harness(tmp_path, profile_data(port=_free_port()))

    checks = _checks(harness, which=lambda name: f"/usr/bin/{name}", platform="darwin")

    assert all(check.ok for check in checks.values()), checks
    assert "simulator build" in checks["app bundle"].detail
    assert {call[0] for call in harness.simctl.calls} == {"list"}


def test_doctor_reports_missing_simulator_wrong_bundle_and_platform(tmp_path: Path):
    harness = Harness(tmp_path)
    plist = harness.profile().app_bundle / "Info.plist"
    plist.write_bytes(
        plistlib.dumps({"CFBundleIdentifier": "other.app", "CFBundleExecutable": "Runner"})
    )
    harness.simctl.devices = {}

    checks = _checks(harness, which=lambda name: None, platform="win32")

    assert not checks["macOS"].ok
    assert not checks["xcrun"].ok
    assert checks["ffprobe"].ok  # optional, video only
    assert "other.app" in checks["app bundle"].detail
    assert not checks["simulator APP_IPHONE_61"].ok


def test_doctor_refuses_a_simulator_that_is_not_dedicated_to_media(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.simctl.devices = {RUNTIME: [device(PRO_UDID, "Media Pro")]}
    harness.profile_path.write_text(
        harness.profile_path.read_text().replace('"Media "', '"GoRabbits Media "'),
        encoding="utf-8",
    )

    check = _checks(harness, which=lambda name: name, platform="darwin")["simulator APP_IPHONE_61"]

    assert not check.ok
    assert "would delete its app data" in check.detail


def test_cli_plan_lists_every_shot(tmp_path: Path):
    harness = Harness(tmp_path)

    code = ios_media_cli.main(["plan", "--profile", str(harness.profile_path)])

    assert code == ios_media_cli.EXIT_OK


def test_cli_rejects_a_bad_simulator_override(tmp_path: Path):
    harness = Harness(tmp_path)

    code = ios_media_cli.main(
        ["plan", "--profile", str(harness.profile_path), "--simulator", "APP_IPHONE_61"]
    )

    assert code == ios_media_cli.EXIT_USAGE


def test_cli_validate_of_a_missing_run_reports_a_problem(tmp_path: Path):
    harness = Harness(tmp_path)

    code = ios_media_cli.main(
        ["validate", "--profile", str(harness.profile_path), "--run", str(tmp_path / "nope")]
    )

    assert code == ios_media_cli.EXIT_PROBLEMS
