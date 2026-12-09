"""Fake-ADB helpers shared by Android picker integration tests."""

import hashlib
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

from screenshot_tool.android_document_picker import run_document_picker
from screenshot_tool.android_emulator import AndroidEmulator
from screenshot_tool.device_hierarchy import (
    extract_visible_text,
    matching_text_nodes,
)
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


def run_picker(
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


def assert_cleanup(runner: FakeCommandRunner, emulator: MagicMock) -> None:
    cleanup = next(command for command in runner.commands if command[-2:-1] == ["-rf"])
    assert cleanup[-1].startswith("/sdcard/Download/screenshot-tool-visual-")
    emulator.stop.assert_called_once_with()


def assert_document_read(runner: FakeCommandRunner, screen: MagicMock) -> None:
    launch = next(command for command in runner.commands if "am" in command)
    content = launch[launch.index("--es") + 2]
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    assert screen.visible_text() == [f"DOCUMENT_READ_OK:{digest}"]


def workflow_mocks(
    runner: FakeCommandRunner,
    *,
    provider_count: int = 1,
    failed_provider_indices: tuple[int, ...] = (),
    download_labels: tuple[str, ...] = ("Download",),
    non_actionable_download_labels: tuple[str, ...] = (),
    download_hierarchy_xml: str | None = None,
    initial_downloads: bool = False,
) -> tuple[MagicMock, MagicMock]:
    screen = MagicMock(spec=DeviceScreen)
    screen.capture_png.return_value = b"\x89PNG\r\n\x1a\nimage"
    screen.count_matching_text_nodes.return_value = provider_count

    def count_matching_text_nodes(label: str, match: TextMatch) -> int:
        if match is TextMatch.EXACT and label in {"Download", "Downloads"}:
            return download_labels.count(label)
        return provider_count

    screen.count_matching_text_nodes.side_effect = count_matching_text_nodes

    def fixture_hierarchy() -> str:
        assert download_hierarchy_xml is not None
        remote_directory = next(
            command[-1]
            for command in runner.commands
            if command[-2:-1] == ["-p"]
        )
        return download_hierarchy_xml.replace(
            "__FIXTURE_FOLDER__", Path(remote_directory).name
        )

    def matching_download_nodes(label: str, match: TextMatch) -> list[object]:
        from screenshot_tool.device_screen import TextNode

        if match is not TextMatch.EXACT:
            return []
        if download_hierarchy_xml is not None:
            _visible, matches = matching_text_nodes(
                fixture_hierarchy(), label, match
            )
            return matches
        matches = [*non_actionable_download_labels, *download_labels]
        return [
            TextNode(
                candidate,
                (50, 70 + index * 50),
                sum(previous == candidate for previous in matches[:index]),
                index >= len(non_actionable_download_labels),
            )
            for index, candidate in enumerate(matches)
            if candidate == label
        ]

    screen.matching_text_nodes.side_effect = matching_download_nodes

    def visible_text(*, before_tap: bool = False) -> list[str]:
        taps = screen.tap_text.call_args_list
        if before_tap:
            taps = taps[:-1]
        if not taps:
            if initial_downloads and download_hierarchy_xml is not None:
                return ["Show roots", *extract_visible_text(fixture_hierarchy())]
            return ["Show roots"]
        label = taps[-1].args[0]
        index = taps[-1].kwargs.get("index")
        if label == "Show roots":
            return ["Example App"] * provider_count
        if label == "Example App":
            if index in failed_provider_indices:
                return ["Show roots"]
            if download_hierarchy_xml is not None:
                return extract_visible_text(fixture_hierarchy())
            return list(
                dict.fromkeys((*non_actionable_download_labels, *download_labels))
            )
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
