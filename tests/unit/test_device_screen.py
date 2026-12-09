"""Tests for reading and controlling Android system windows through adb."""

import subprocess
from unittest.mock import MagicMock

import pytest

from screenshot_tool.live_types import LiveError


def test_count_matching_text_nodes_counts_duplicate_labels_in_hierarchy_order():
    from screenshot_tool.device_screen import DeviceScreen
    from screenshot_tool.live_input import TextMatch

    xml = """<hierarchy>
      <node text="Media File Explorer" bounds="[0,0][20,20]" />
      <node text="Other" bounds="[20,0][40,20]" />
      <node text="Media File Explorer" bounds="[40,0][60,20]" />
    </hierarchy>"""
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [
        subprocess.CompletedProcess([], 0, stdout=""),
        subprocess.CompletedProcess([], 0, stdout=xml),
    ]
    screen = DeviceScreen(runner, "adb", "emulator-5554")

    assert screen.count_matching_text_nodes("Media File Explorer", TextMatch.CONTAINS) == 2
    assert runner.run.call_args_list[0].args[0] == [
        "adb",
        "-s",
        "emulator-5554",
        "shell",
        "uiautomator",
        "dump",
        "/sdcard/window_dump.xml",
    ]


def test_actionable_text_nodes_excludes_duplicate_non_actionable_context():
    from screenshot_tool.device_screen import DeviceScreen
    from screenshot_tool.live_input import TextMatch

    xml = """<hierarchy>
      <node text="Downloads" clickable="false" bounds="[0,0][100,40]" />
      <node text="" clickable="true" bounds="[0,50][100,90]">
        <node text="Downloads" clickable="false" bounds="[10,55][90,85]" />
      </node>
    </hierarchy>"""
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [
        subprocess.CompletedProcess([], 0, stdout=""),
        subprocess.CompletedProcess([], 0, stdout=xml),
    ]
    screen = DeviceScreen(runner, "adb", "emulator-5554")

    nodes = screen.actionable_text_nodes("Downloads", TextMatch.EXACT)

    assert len(nodes) == 1
    assert nodes[0].center == (50, 70)
    assert nodes[0].index == 1


def test_capture_png_uses_binary_adb_and_checks_signature():
    from screenshot_tool.device_screen import DeviceScreen

    runner = MagicMock(spec=subprocess)
    runner.run.return_value = subprocess.CompletedProcess([], 0, stdout=b"\x89PNG\r\n\x1a\nimage")
    screen = DeviceScreen(runner, "adb", "emulator-5554")

    assert screen.capture_png() == b"\x89PNG\r\n\x1a\nimage"
    args, kwargs = runner.run.call_args
    assert args[0] == ["adb", "-s", "emulator-5554", "exec-out", "screencap", "-p"]
    assert kwargs["text"] is False
    assert kwargs["timeout"] == 30.0


def test_home_uses_selected_serial_and_android_home_key():
    from screenshot_tool.device_screen import DeviceScreen

    runner = MagicMock(spec=subprocess)
    screen = DeviceScreen(runner, "adb", "emulator-5556")

    screen.home()

    runner.run.assert_called_once_with(
        ["adb", "-s", "emulator-5556", "shell", "input", "keyevent", "KEYCODE_HOME"],
        capture_output=True,
        check=True,
        text=True,
        timeout=30.0,
    )


def test_device_screen_adb_timeout_names_command():
    from screenshot_tool.device_screen import DeviceScreen

    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = subprocess.TimeoutExpired(
        ["adb", "-s", "emulator-5554", "shell", "dumpsys", "activity"], 30
    )
    screen = DeviceScreen(runner, "adb", "emulator-5554")

    with pytest.raises(LiveError, match=r"adb.*dumpsys.*activity"):
        screen.foreground_package()


def test_capture_png_rejects_non_png_data():
    from screenshot_tool.device_screen import DeviceScreen

    runner = MagicMock(spec=subprocess)
    runner.run.return_value = subprocess.CompletedProcess([], 0, stdout=b"not an image")
    screen = DeviceScreen(runner, "adb", "emulator-5554")

    with pytest.raises(LiveError, match="PNG"):
        screen.capture_png()


def test_capture_png_adb_timeout_names_command():
    from screenshot_tool.device_screen import DeviceScreen

    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = subprocess.TimeoutExpired(
        ["adb", "-s", "emulator-5554", "exec-out", "screencap", "-p"], 30
    )
    screen = DeviceScreen(runner, "adb", "emulator-5554")

    with pytest.raises(LiveError, match=r"adb.*screencap"):
        screen.capture_png()


@pytest.mark.parametrize(
    ("rotation", "expected"),
    [(0, (270, 576)), (1, (600, 259)), (3, (600, 259))],
)
def test_tap_maps_screen_fractions_to_pixels(rotation, expected):
    from screenshot_tool.device_screen import DeviceScreen

    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [
        subprocess.CompletedProcess([], 0, stdout="Physical size: 1080x2400\n"),
        subprocess.CompletedProcess(
            [], 0, stdout=f"mOverrideDisplayInfo=DisplayInfo{{rotation {rotation}}}"
        ),
        subprocess.CompletedProcess([], 0, stdout=""),
    ]
    screen = DeviceScreen(runner, "adb", "emulator-5554")

    screen.tap(0.25, 0.24)

    assert runner.run.call_args.args[0][-4:] == ["input", "tap", str(expected[0]), str(expected[1])]


def test_swipe_maps_fractions_and_uses_default_duration():
    from screenshot_tool.device_screen import DeviceScreen

    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [
        subprocess.CompletedProcess([], 0, stdout="Physical size: 1080x2400\n"),
        subprocess.CompletedProcess(
            [], 0, stdout="mOverrideDisplayInfo=DisplayInfo{rotation 0}"
        ),
        subprocess.CompletedProcess([], 0, stdout="Physical size: 1080x2400\n"),
        subprocess.CompletedProcess(
            [], 0, stdout="mOverrideDisplayInfo=DisplayInfo{rotation 0}"
        ),
        subprocess.CompletedProcess([], 0, stdout=""),
    ]
    screen = DeviceScreen(runner, "adb", "emulator-5554")

    screen.swipe((0.1, 0.2), (0.8, 0.9), None)

    assert runner.run.call_args.args[0][-7:] == [
        "input",
        "swipe",
        "108",
        "480",
        "864",
        "2160",
        "300",
    ]

