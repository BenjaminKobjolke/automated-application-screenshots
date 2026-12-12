"""Read and control the visible Android device screen through adb."""

from __future__ import annotations

import subprocess
from typing import Any, Protocol

from screenshot_tool.android_device_lock import (
    DeviceLockState,
    observe_device_lock,
    wake_and_dismiss,
)
from screenshot_tool.android_emulator_runtime import ADB_TIMEOUT_SECONDS, run_adb
from screenshot_tool.device_hierarchy import (
    TextNode,
    extract_visible_text,
    find_text_node,
    matching_text_nodes,
    parse_foreground_package,
)
from screenshot_tool.emulator_rotation import parse_display_rotation, parse_wm_size
from screenshot_tool.live_input import TextMatch
from screenshot_tool.live_types import LiveError

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_DEFAULT_SWIPE_DURATION_MS = 300
_DUMP_PATH = "/sdcard/window_dump.xml"


class CommandRunner(Protocol):
    """Subprocess interface used for text and binary adb commands."""

    def run(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]: ...


class DeviceScreen:
    """Capture or drive the full Android screen without involving the app connector."""

    def __init__(self, runner: CommandRunner, adb: str, serial: str) -> None:
        self._runner = runner
        self._adb = adb
        self._serial = serial

    def foreground_package(self, timeout: float = ADB_TIMEOUT_SECONDS) -> str | None:
        """Return the package owning Android's resumed activity, when available."""
        return parse_foreground_package(
            self._run("shell", "dumpsys", "activity", "activities", timeout=timeout)
        )

    def home(self) -> None:
        """Send Android Home to the selected device."""
        self._run("shell", "input", "keyevent", "KEYCODE_HOME")

    def launch_app(self, package: str, timeout: float = ADB_TIMEOUT_SECONDS) -> None:
        """Bring one known package to the foreground through Android's launcher."""
        self._run("shell", "monkey", "-p", package, "1", timeout=timeout)

    def device_lock_state(self, timeout: float = 5.0) -> DeviceLockState:
        """Observe power and keyguard state independently of the foreground package."""
        return observe_device_lock(self._runner, self._adb, self._serial, timeout)

    def wake_and_dismiss(self, timeout: float = 30.0) -> None:
        """Wake and dismiss keyguard on this screen's selected device."""
        wake_and_dismiss(self._runner, self._adb, self._serial, timeout)

    def capture_png(self) -> bytes:
        """Capture the full device display as PNG bytes."""
        try:
            result = run_adb(
                self._runner,
                self._args("exec-out", "screencap", "-p"),
                capture_output=True,
                check=True,
                text=False,
            )
        except subprocess.CalledProcessError as error:
            raise _command_error(error) from error
        image = result.stdout
        if not isinstance(image, bytes) or not image.startswith(_PNG_SIGNATURE):
            raise LiveError("Android device screencap did not return a PNG image")
        return image

    def tap(self, x: float, y: float) -> None:
        """Tap screen fractions, mapped to the current full-device pixel dimensions."""
        px, py = self._point((x, y))
        self._run("shell", "input", "tap", str(px), str(py))

    def swipe(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        duration_ms: int | None = None,
    ) -> None:
        """Swipe between full-device screen fractions."""
        x1, y1 = self._point(start)
        x2, y2 = self._point(end)
        duration = duration_ms if duration_ms is not None else _DEFAULT_SWIPE_DURATION_MS
        self._run("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration))

    def tap_text(
        self, text: str, match: TextMatch | None = None, index: int | None = None
    ) -> TextNode:
        """Tap a visible Android UI hierarchy label."""
        node = find_text_node(self.hierarchy_xml(), text, match, index)
        self._run("shell", "input", "tap", str(node.center[0]), str(node.center[1]))
        return node

    def hierarchy_xml(self) -> str:
        """Return the current Android UI hierarchy as XML."""
        self._run("shell", "uiautomator", "dump", _DUMP_PATH)
        return self._run("exec-out", "cat", _DUMP_PATH)

    def visible_text(self) -> list[str]:
        """Read text and accessibility labels from the current Android UI hierarchy."""
        return extract_visible_text(self.hierarchy_xml())

    def count_matching_text_nodes(self, text: str, match: TextMatch | None = None) -> int:
        """Count matching hierarchy nodes in screen order using tap_text's rules."""
        return len(self.matching_text_nodes(text, match))

    def actionable_text_nodes(
        self, text: str, match: TextMatch | None = None
    ) -> list[TextNode]:
        """Return matching nodes that can be tapped directly or through a clickable row."""
        return [node for node in self.matching_text_nodes(text, match) if node.actionable]

    def matching_text_nodes(
        self, text: str, match: TextMatch | None = None
    ) -> list[TextNode]:
        """Return every matching hierarchy node, including non-actionable context labels."""
        _visible, matched = matching_text_nodes(self.hierarchy_xml(), text, match)
        return matched

    def _point(self, point: tuple[float, float]) -> tuple[int, int]:
        width, height = parse_wm_size(self._run("shell", "wm", "size"))
        rotation = parse_display_rotation(self._run("shell", "dumpsys", "display"))
        if rotation in (1, 3):
            width, height = height, width
        x, y = point
        return int(width * x), int(height * y)

    def _run(self, *arguments: str, timeout: float = ADB_TIMEOUT_SECONDS) -> str:
        try:
            result = run_adb(
                self._runner,
                self._args(*arguments),
                capture_output=True,
                check=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.CalledProcessError as error:
            raise _command_error(error) from error
        return result.stdout

    def _args(self, *arguments: str) -> list[str]:
        return [self._adb, "-s", self._serial, *arguments]


def _command_error(error: subprocess.CalledProcessError) -> LiveError:
    """Convert adb subprocess failures to the live session's user-facing error."""
    stderr = error.stderr
    if isinstance(stderr, bytes):
        stderr = stderr.decode(errors="replace")
    detail = str(stderr).strip() or str(error)
    return LiveError(f"Android device command failed: {detail}", output=detail)
