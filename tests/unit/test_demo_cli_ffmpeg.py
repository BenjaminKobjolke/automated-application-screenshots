"""A desktop demo recorded by ffmpeg: what the run starts, passes on and cleans up."""

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, create_autospec

import pytest

from screenshot_tool import config
from screenshot_tool import demo_cli as demo_cli_module
from screenshot_tool.demo_cli import DemoCLI
from screenshot_tool.demo_server import DemoServer

# Drives the desktop-launch path with its Win32 parts faked.
pytestmark = pytest.mark.usefixtures("pretend_windows_host")


def test_ffmpeg_demo_streams_the_window_and_hands_the_steps_to_the_app(tmp_path, monkeypatch):
    from screenshot_tool import desktop_demo, window_recorder
    from screenshot_tool.recorder import Recorder
    from screenshot_tool.window_finder import WindowFinder
    from screenshot_tool.window_geometry import WindowGeometry
    from screenshot_tool.window_stacking import WindowStacking

    audio = tmp_path / "scene.wav"
    audio.write_bytes(b"riff")
    steps = [{"type": "pause", "seconds": 0, "at": 1}]
    data = {
        "process_name": "python.exe",
        "title_substring": "FastCalculator",
        "launch": {"command": ["app", "--automation-demo", "{demo_id}"], "cwd": None},
        "output_dir": str(tmp_path / "out"),
        "demos": [
            {"id": 701, "name": "scene_01", "fps": 30, "formats": ["mp4"],
             "recorder": "ffmpeg", "audio": str(audio), "steps": steps}
        ],
    }  # fmt: skip
    path = tmp_path / "app.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    config.load_config(path)

    launched: dict[str, object] = {}
    app = MagicMock(spec=subprocess.Popen)

    def popen(cmd, **_kwargs):
        steps_file = cmd[cmd.index("--automation-demo-steps") + 1]
        launched["steps_file"] = steps_file
        with open(steps_file, encoding="utf-8") as handle:
            launched["steps"] = json.load(handle)
        return app

    monkeypatch.setattr(demo_cli_module.subprocess, "Popen", popen)
    monkeypatch.setattr(demo_cli_module, "DemoServer", lambda: MagicMock(spec=DemoServer, port=1))
    monkeypatch.setattr(demo_cli_module.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(desktop_demo, "_accept_connection", lambda *_args: True)
    monkeypatch.setattr(desktop_demo, "_wait_for_started_hwnd", lambda *_args: 5)
    monkeypatch.setattr(desktop_demo, "_event_loop", lambda *_args: True)
    monkeypatch.setattr(desktop_demo, "_shutdown", lambda _proc: None)
    for owner, names in (
        (WindowFinder, ("get_window_title", "bring_to_foreground")),
        (WindowGeometry, ("move_into_work_area",)),
        (WindowStacking, ("set_topmost", "minimize_all")),
    ):
        for name in names:
            monkeypatch.setattr(owner, name, create_autospec(getattr(owner, name)))
    frame_thread = create_autospec(Recorder.start)
    monkeypatch.setattr(Recorder, "start", frame_thread)
    screen = MagicMock(spec=window_recorder.WindowRecorder)
    screen.start.return_value = True
    screen.finish.return_value = True
    make_screen = create_autospec(window_recorder.WindowRecorder, return_value=screen)
    monkeypatch.setattr(window_recorder, "WindowRecorder", make_screen)

    assert DemoCLI()._run_demo(config.settings.demos[0]) is True

    take = tmp_path / "out" / "demos" / "scene_01" / "demo.mp4"
    make_screen.assert_called_once_with(5, 30, take, audio)
    screen.start.assert_called_once()
    screen.finish.assert_called_once()
    frame_thread.assert_not_called()
    assert launched["steps"] == steps
    assert not Path(str(launched["steps_file"])).exists()
