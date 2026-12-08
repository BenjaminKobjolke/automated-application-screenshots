"""Fake-ADB integration coverage for the Android picker workflow."""

import hashlib
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

from screenshot_tool.android_document_picker import run_document_picker
from screenshot_tool.android_emulator import AndroidEmulator
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_input import TextMatch
from screenshot_tool.live_types import LiveError


class FakeCommandRunner:
    """Record host and adb invocations while creating the caller APK on build."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def run(self, args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        self.commands.append(args)
        if args[0] == "gradle" or args[:3] == ["cmd", "/c", "gradle"]:
            app_root = Path(args[args.index("-p") + 1])
            apk = app_root / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
            apk.parent.mkdir(parents=True, exist_ok=True)
            apk.write_bytes(b"fake apk")
            return subprocess.CompletedProcess(args, 0, stdout="BUILD SUCCESSFUL", stderr="")
        stdout = "package:/data/app/target.apk\n" if args[-2:] == ["path", "de.example.target"] else ""
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")


def _settings() -> LiveSettings:
    return LiveSettings(target=LiveTarget.ANDROID_EMULATOR, port=8765, avd="Test_AVD")


def _workflow_mocks(
    runner: FakeCommandRunner,
    *,
    provider_count: int = 1,
    failed_provider_indices: tuple[int, ...] = (),
) -> tuple[MagicMock, MagicMock]:
    screen = MagicMock(spec=DeviceScreen)
    screen.capture_png.return_value = b"\x89PNG\r\n\x1a\nimage"
    screen.count_matching_text_nodes.return_value = provider_count

    def visible_text() -> list[str]:
        taps = screen.tap_text.call_args_list
        if not taps:
            return ["Show roots"]
        label = taps[-1].args[0]
        index = taps[-1].kwargs.get("index")
        if label == "Show roots":
            return ["Example App"] * provider_count
        if label == "Example App":
            return ["Show roots"] if index in failed_provider_indices else ["Download"]
        if label == "Download":
            directory = next(command[-1] for command in runner.commands if command[-2:-1] == ["-p"])
            return [Path(directory).name]
        if label.startswith("screenshot-tool-visual-"):
            return ["sample.txt"]
        if label == "sample.txt":
            launch = next(command for command in runner.commands if "am" in command)
            content = launch[launch.index("--es") + 2]
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            return [f"DOCUMENT_READ_OK:{digest}"]
        return []

    screen.visible_text.side_effect = visible_text
    emulator = MagicMock(spec=AndroidEmulator)
    emulator.ensure.return_value = "emulator-5554"
    emulator.adb_path.return_value = "adb"
    emulator.device_screen.return_value = screen
    return emulator, screen


def test_fake_adb_workflow_builds_installs_captures_and_cleans_fixture(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner)
    output = tmp_path / "captures"

    picker_image, result_image = run_document_picker(
        _settings(),
        "de.example.target",
        "Example App",
        output,
        runner=runner,
        emulator_factory=lambda **_kwargs: emulator,
    )

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    assert screen.capture_png.call_count == 2
    tapped_labels = [call.args[0] for call in screen.tap_text.call_args_list]
    assert tapped_labels[:3] == ["Show roots", "Example App", "Download"]
    assert tapped_labels[3].startswith("screenshot-tool-visual-")
    assert tapped_labels[4] == "sample.txt"
    build_command = next(
        command
        for command in runner.commands
        if command[0] == "gradle" or command[:3] == ["cmd", "/c", "gradle"]
    )
    prefix = ["cmd", "/c"] if sys.platform == "win32" else []
    assert build_command == prefix + [
        "gradle",
        "-p",
        str(Path(__file__).parent.parent.parent / "test_apps" / "android_document_picker"),
        "assembleDebug",
        "assembleAndroidTest",
        "--no-daemon",
    ]
    cleanup = next(command for command in runner.commands if command[-2:-1] == ["-rf"])
    assert cleanup[-1].startswith("/sdcard/Download/screenshot-tool-visual-")
    emulator.stop.assert_called_once_with()


def test_failed_capture_still_cleans_own_fixture_and_stops_emulator(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner)
    screen.capture_png.side_effect = RuntimeError("capture failed")

    with pytest.raises(RuntimeError, match="capture failed"):
        run_document_picker(
            _settings(),
            "de.example.target",
            "Example App",
            tmp_path,
            runner=runner,
            emulator_factory=lambda **_kwargs: emulator,
        )

    cleanup = next(command for command in runner.commands if command[-2:-1] == ["-rf"])
    assert cleanup[-1].startswith("/sdcard/Download/screenshot-tool-visual-")
    emulator.stop.assert_called_once_with()


def test_duplicate_provider_label_tries_entries_until_download_and_captures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from screenshot_tool import android_picker_flow

    monkeypatch.setattr(android_picker_flow, "_PROVIDER_ROOT_TIMEOUT_SECONDS", 0.01)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, provider_count=2, failed_provider_indices=(0,)
    )
    output = tmp_path / "captures"

    picker_image, result_image = run_document_picker(
        _settings(),
        "de.example.target",
        "Example App",
        output,
        runner=runner,
        emulator_factory=lambda **_kwargs: emulator,
    )

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    assert screen.capture_png.call_count == 2
    provider_taps = [
        call_item
        for call_item in screen.tap_text.call_args_list
        if call_item.args[0] == "Example App"
    ]
    assert provider_taps == [
        call("Example App", TextMatch.CONTAINS, index=0),
        call("Example App", TextMatch.CONTAINS, index=1),
    ]
    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels[:5] == [
        "Show roots",
        "Example App",
        "Show roots",
        "Example App",
        "Download",
    ]
    launch = next(command for command in runner.commands if "am" in command)
    expected_text = launch[launch.index("--es") + 2]
    expected_digest = hashlib.sha256(expected_text.encode("utf-8")).hexdigest()
    assert screen.visible_text() == [f"DOCUMENT_READ_OK:{expected_digest}"]
    cleanup = next(command for command in runner.commands if command[-2:-1] == ["-rf"])
    assert cleanup[-1].startswith("/sdcard/Download/screenshot-tool-visual-")
    emulator.stop.assert_called_once_with()


def test_provider_entries_without_download_report_failure_and_clean_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from screenshot_tool import android_picker_flow

    monkeypatch.setattr(android_picker_flow, "_PROVIDER_ROOT_TIMEOUT_SECONDS", 0.01)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, provider_count=2, failed_provider_indices=(0, 1)
    )

    with pytest.raises(LiveError, match='Example App.*2 entries'):
        run_document_picker(
            _settings(),
            "de.example.target",
            "Example App",
            tmp_path,
            runner=runner,
            emulator_factory=lambda **_kwargs: emulator,
        )

    provider_taps = [
        call_item
        for call_item in screen.tap_text.call_args_list
        if call_item.args[0] == "Example App"
    ]
    assert provider_taps == [
        call("Example App", TextMatch.CONTAINS, index=0),
        call("Example App", TextMatch.CONTAINS, index=1),
    ]
    cleanup = next(command for command in runner.commands if command[-2:-1] == ["-rf"])
    assert cleanup[-1].startswith("/sdcard/Download/screenshot-tool-visual-")
    emulator.stop.assert_called_once_with()
