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


def _run_picker(
    output: Path, runner: FakeCommandRunner, emulator: MagicMock
) -> tuple[Path, Path]:
    return run_document_picker(
        _settings(),
        "de.example.target",
        "Example App",
        output,
        runner=runner,
        emulator_factory=lambda **_kwargs: emulator,
    )


def _assert_cleanup(runner: FakeCommandRunner, emulator: MagicMock) -> None:
    cleanup = next(command for command in runner.commands if command[-2:-1] == ["-rf"])
    assert cleanup[-1].startswith("/sdcard/Download/screenshot-tool-visual-")
    emulator.stop.assert_called_once_with()


def _assert_document_read(runner: FakeCommandRunner, screen: MagicMock) -> None:
    launch = next(command for command in runner.commands if "am" in command)
    content = launch[launch.index("--es") + 2]
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    assert screen.visible_text() == [f"DOCUMENT_READ_OK:{digest}"]


def _workflow_mocks(
    runner: FakeCommandRunner,
    *,
    provider_count: int = 1,
    failed_provider_indices: tuple[int, ...] = (),
    download_labels: tuple[str, ...] = ("Download",),
) -> tuple[MagicMock, MagicMock]:
    screen = MagicMock(spec=DeviceScreen)
    screen.capture_png.return_value = b"\x89PNG\r\n\x1a\nimage"
    screen.count_matching_text_nodes.return_value = provider_count

    def count_matching_text_nodes(label: str, match: TextMatch) -> int:
        if match is TextMatch.EXACT and label in {"Download", "Downloads"}:
            return download_labels.count(label)
        return provider_count

    screen.count_matching_text_nodes.side_effect = count_matching_text_nodes

    def visible_text(*, before_tap: bool = False) -> list[str]:
        taps = screen.tap_text.call_args_list
        if before_tap:
            taps = taps[:-1]
        if not taps:
            return ["Show roots"]
        label = taps[-1].args[0]
        index = taps[-1].kwargs.get("index")
        if label == "Show roots":
            return ["Example App"] * provider_count
        if label == "Example App":
            return ["Show roots"] if index in failed_provider_indices else list(download_labels)
        if label in {"Download", "Downloads"}:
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

    def tap_text(label: str, match: TextMatch, **_kwargs: object) -> None:
        if match is TextMatch.EXACT and label not in visible_text(before_tap=True):
            raise LiveError(f'No exact fake UI row matches "{label}"')

    screen.tap_text.side_effect = tap_text
    emulator = MagicMock(spec=AndroidEmulator)
    emulator.ensure.return_value = "emulator-5554"
    emulator.adb_path.return_value = "adb"
    emulator.device_screen.return_value = screen
    return emulator, screen


def test_fake_adb_workflow_builds_installs_captures_and_cleans_fixture(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner)
    output = tmp_path / "captures"

    picker_image, result_image = _run_picker(output, runner, emulator)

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
    assert build_command == [
        *prefix,
        "gradle",
        "-p",
        str(Path(__file__).parent.parent.parent / "test_apps" / "android_document_picker"),
        "assembleDebug",
        "assembleAndroidTest",
        "--no-daemon",
    ]
    _assert_cleanup(runner, emulator)


def test_failed_capture_still_cleans_own_fixture_and_stops_emulator(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner)
    screen.capture_png.side_effect = RuntimeError("capture failed")

    with pytest.raises(RuntimeError, match="capture failed"):
        _run_picker(tmp_path, runner, emulator)

    _assert_cleanup(runner, emulator)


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

    picker_image, result_image = _run_picker(output, runner, emulator)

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
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)


@pytest.mark.parametrize("download_label", ["Download", "Downloads"])
def test_picker_selects_exact_download_folder_label_and_captures(
    tmp_path: Path, download_label: str
):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner, download_labels=(download_label,))

    picker_image, result_image = _run_picker(tmp_path, runner, emulator)

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    assert screen.capture_png.call_count == 2
    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels[:3] == ["Show roots", "Example App", download_label]
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)


@pytest.mark.parametrize(
    ("download_labels", "error"),
    [
        ((), "Download or Downloads"),
        (("Download", "Downloads"), "ambiguous"),
    ],
)
def test_picker_rejects_missing_or_ambiguous_download_label_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    download_labels: tuple[str, ...],
    error: str,
):
    from screenshot_tool import android_picker_flow

    monkeypatch.setattr(android_picker_flow, "_PROVIDER_ROOT_TIMEOUT_SECONDS", 0.01)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner, download_labels=download_labels)

    with pytest.raises(LiveError, match=error):
        _run_picker(tmp_path, runner, emulator)

    selected_folder_labels = [
        tap.args[0]
        for tap in screen.tap_text.call_args_list
        if tap.args[0] in {"Download", "Downloads"}
    ]
    assert selected_folder_labels == []
    _assert_cleanup(runner, emulator)


def test_provider_entries_without_download_report_failure_and_clean_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from screenshot_tool import android_picker_flow

    monkeypatch.setattr(android_picker_flow, "_PROVIDER_ROOT_TIMEOUT_SECONDS", 0.01)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, provider_count=2, failed_provider_indices=(0, 1)
    )

    with pytest.raises(LiveError, match=r"Example App.*2 entries"):
        _run_picker(tmp_path, runner, emulator)

    provider_taps = [
        call_item
        for call_item in screen.tap_text.call_args_list
        if call_item.args[0] == "Example App"
    ]
    assert provider_taps == [
        call("Example App", TextMatch.CONTAINS, index=0),
        call("Example App", TextMatch.CONTAINS, index=1),
    ]
    _assert_cleanup(runner, emulator)
