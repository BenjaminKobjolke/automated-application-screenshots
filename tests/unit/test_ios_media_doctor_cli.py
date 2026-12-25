"""Read-only doctor checks and the screenshot-ios-media command line."""

import errno
import plistlib
import socket
from pathlib import Path
from unittest.mock import Mock

import pytest
from fake_simctl import PRO_UDID, RUNTIME, device
from ios_media_helpers import Harness

from screenshot_tool import ios_media_cli, ios_media_doctor
from screenshot_tool.ios_media_doctor import run_doctor
from screenshot_tool.ios_simulator import SimulatorInventory


def _checks(harness: Harness, **kwargs) -> dict:
    checks = run_doctor(harness.profile(), SimulatorInventory(harness.simctl), **kwargs)
    return {check.name: check for check in checks}


@pytest.fixture(autouse=True)
def doctor_socket(monkeypatch: pytest.MonkeyPatch) -> Mock:
    probe = Mock(spec=socket.socket)
    socket_module = Mock(
        spec=socket,
        socket=Mock(spec=socket.socket, return_value=probe),
        AF_INET=socket.AF_INET,
        SOCK_STREAM=socket.SOCK_STREAM,
    )
    monkeypatch.setattr(ios_media_doctor, "socket", socket_module)
    return probe


@pytest.mark.parametrize(
    ("bind_error", "port_ok", "detail"),
    [
        (None, True, "is free"),
        (OSError(errno.EADDRINUSE, "address already in use"), False, "is in use"),
    ],
)
def test_doctor_checks_port_and_leaves_ready_mac_untouched(
    tmp_path: Path,
    doctor_socket: Mock,
    bind_error: OSError | None,
    port_ok: bool,
    detail: str,
) -> None:
    harness = Harness(tmp_path)
    doctor_socket.bind.side_effect = bind_error

    checks = _checks(harness, which=lambda name: f"/usr/bin/{name}", platform="darwin")

    assert checks["port"].ok is port_ok
    assert detail in checks["port"].detail
    assert all(check.ok for name, check in checks.items() if name != "port"), checks
    doctor_socket.bind.assert_called_once_with(("127.0.0.1", harness.profile().port))
    doctor_socket.close.assert_called_once_with()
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
