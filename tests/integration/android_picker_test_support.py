"""Fake-ADB helpers shared by Android picker integration tests."""

import hashlib
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

from screenshot_tool.android_document_picker import run_document_picker
from screenshot_tool.android_emulator import AndroidEmulator
from screenshot_tool.device_hierarchy import (
    HierarchyNodeContext,
    TextNode,
    extract_visible_text,
    matching_text_nodes,
)
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_input import TextMatch
from screenshot_tool.live_types import LiveError

_ROOTS_LIST = HierarchyNodeContext(
    "android.widget.ListView", "com.google.android.documentsui:id/roots_list", "", "", "false", ""
)
_APPS_ROW = HierarchyNodeContext(
    "android.widget.LinearLayout", "com.google.android.documentsui:id/apps_row", "", "", "false", ""
)


class FakeCommandRunner:
    """Record host and adb invocations while creating the caller APK on build."""

    def __init__(self, *, fail_fixture_diagnostics: bool = False) -> None:
        self.commands: list[list[str]] = []
        self.fail_fixture_diagnostics = fail_fixture_diagnostics

    def run(self, args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        self.commands.append(args)
        if self.fail_fixture_diagnostics and (
            "ls" in args or ("cat" in args and args[-1].endswith("/sample.txt"))
        ):
            raise subprocess.CalledProcessError(1, args, stderr="diagnostic failed")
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


def _fixture_hierarchy(runner: FakeCommandRunner, hierarchy_xml: str) -> str:
    remote_directory = next(
        command[-1]
        for command in runner.commands
        if command[-2:-1] == ["-p"]
    )
    return hierarchy_xml.replace(
        "__FIXTURE_FOLDER__", Path(remote_directory).name
    )


def workflow_mocks(
    runner: FakeCommandRunner,
    *,
    provider_count: int = 1,
    failed_provider_indices: tuple[int, ...] = (),
    non_actionable_download_labels: tuple[str, ...] = (),
    download_hierarchy_xml: str | None = None,
    provider_root_hierarchy_xml: str | None = None,
    initial_downloads: bool = False,
    initial_download_hierarchy_xml: str | None = None,
    fixture_listing: tuple[str, ...] | None = None,
    covered_provider_chip: bool = False,
) -> tuple[MagicMock, MagicMock]:
    screen = MagicMock(spec=DeviceScreen)
    screen.capture_png.return_value = b"\x89PNG\r\n\x1a\nimage"
    screen.hierarchy_xml = MagicMock(return_value="<hierarchy />")

    def fixture_hierarchy() -> str:
        assert download_hierarchy_xml is not None
        return _fixture_hierarchy(runner, download_hierarchy_xml)

    def initial_hierarchy() -> str:
        source = initial_download_hierarchy_xml or download_hierarchy_xml
        assert source is not None
        return _fixture_hierarchy(runner, source)

    def provider_root_hierarchy() -> str:
        if provider_root_hierarchy_xml is not None:
            return provider_root_hierarchy_xml
        fixture = (
            Path(__file__).parent.parent
            / "fixtures"
            / "android_picker_shared_storage_hierarchy.xml"
        )
        return fixture.read_text(encoding="utf-8")

    def provider_entries(label: str) -> list[TextNode]:
        # Android 36 shows an app chip with the provider name behind the open roots drawer.
        contexts = ([_APPS_ROW] if covered_provider_chip else []) + [_ROOTS_LIST] * provider_count
        return [
            TextNode(label, (0, 0), index, True, (context,))
            for index, context in enumerate(contexts)
        ]

    def current_nodes(label: str, match: TextMatch) -> list[TextNode]:
        taps = screen.tap_text.call_args_list
        last_label = taps[-1].args[0] if taps else None
        if match is not TextMatch.EXACT:
            if label == "Example App" and last_label == "Show roots":
                return provider_entries(label)
            return []
        if last_label == "Example App":
            if taps[-1].kwargs.get("index") in failed_provider_indices:
                return []
            hierarchy = provider_root_hierarchy()
        elif last_label in {"Download", "Downloads"}:
            hierarchy = fixture_hierarchy()
        elif last_label and last_label.startswith("screenshot-tool-visual-"):
            if any(tap.args[0] == "Download" for tap in taps[:-1]):
                return []
            hierarchy = fixture_hierarchy()
        elif initial_downloads and not taps:
            hierarchy = initial_hierarchy()
        else:
            hierarchy = provider_root_hierarchy()
        _visible, matches = matching_text_nodes(hierarchy, label, match)
        return matches

    screen.matching_text_nodes.side_effect = current_nodes
    screen.actionable_text_nodes.side_effect = lambda label, match: [
        node for node in current_nodes(label, match) if node.actionable
    ]

    def visible_text(*, before_tap: bool = False) -> list[str]:
        taps = screen.tap_text.call_args_list
        if before_tap:
            taps = taps[:-1]
        if not taps:
            if initial_downloads and download_hierarchy_xml is not None:
                return ["Show roots", *extract_visible_text(initial_hierarchy())]
            return ["Show roots"]
        label = taps[-1].args[0]
        index = taps[-1].kwargs.get("index")
        if label == "Show roots":
            return ["Example App"] * provider_count
        if label == "Example App":
            if index in failed_provider_indices:
                return ["Show roots"]
            if non_actionable_download_labels:
                return list(non_actionable_download_labels)
            return extract_visible_text(provider_root_hierarchy())
        if label in {"Download", "Downloads"}:
            return extract_visible_text(fixture_hierarchy())
        if label.startswith("screenshot-tool-visual-"):
            if fixture_listing is not None:
                return list(fixture_listing)
            if not any(tap.args[0] == "Download" for tap in taps[:-1]):
                return extract_visible_text(fixture_hierarchy())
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
