"""Tests for pending stills and still export behavior."""

from unittest.mock import MagicMock

from PIL import Image

from screenshot_tool import desktop_demo
from screenshot_tool.capture import WindowCapture
from screenshot_tool.config import DemoSpec
from screenshot_tool.recorder import Recorder


def test_pending_stills_capture_target_hwnd_and_keep_default_frame(tmp_path, monkeypatch):
    recorder = Recorder(1, 10, tmp_path)
    captured_hwnds = []
    recorder.request_still("main")
    recorder.request_still("second", 77)
    frame = Image.new("RGB", (10, 10))

    def capture(hwnd: int) -> Image.Image:
        captured_hwnds.append(hwnd)
        return Image.new("RGB", (30, 20))

    monkeypatch.setattr(WindowCapture, "capture_window", capture)

    recorder._save_pending_stills(frame)

    assert captured_hwnds == [77]
    with Image.open(tmp_path / "main.png") as image:
        assert image.size == (10, 10)
    with Image.open(tmp_path / "second.png") as image:
        assert image.size == (30, 20)


def test_pending_target_capture_failure_logs_and_saves_other_stills(tmp_path, monkeypatch):
    recorder = Recorder(1, 10, tmp_path)
    recorder.request_still("failed", 77)
    recorder.request_still("main")
    error = MagicMock()
    monkeypatch.setattr("screenshot_tool.recorder.AppLogger.error", error)

    def capture(hwnd: int) -> Image.Image:
        if hwnd == 77:
            raise RuntimeError("window gone")
        return Image.new("RGB", (10, 10))

    monkeypatch.setattr(WindowCapture, "capture_window", capture)

    recorder._save_pending_stills(Image.new("RGB", (10, 10)))

    assert not (tmp_path / "failed.png").exists()
    assert (tmp_path / "main.png").exists()
    error.assert_called_once_with("Still capture failed for 'failed' (hwnd 77): window gone")


def test_pending_still_is_scaled_without_changing_recorded_frame(tmp_path):
    recorder = Recorder(1, 10, tmp_path, max_size=(1920, 1080))
    recorder.request_still("next")
    frame = Image.new("RGB", (3840, 2160))

    recorder._save_pending_stills(frame)

    assert frame.size == (3840, 2160)
    with Image.open(tmp_path / "next.png") as image:
        assert image.size == (1920, 1080)


def test_export_allows_stills_only_demo_without_frames(tmp_path, monkeypatch):
    recorder = MagicMock(spec=Recorder)
    recorder.frames = []
    recorder.saved_stills = ["home"]
    error = MagicMock()
    monkeypatch.setattr(desktop_demo.AppLogger, "error", error)
    monkeypatch.setattr(desktop_demo, "export_gif", MagicMock())
    monkeypatch.setattr(desktop_demo, "export_mp4", MagicMock())

    desktop_demo._export(DemoSpec(id=1, name="demo", formats=()), recorder, tmp_path)

    error.assert_not_called()
    desktop_demo.export_gif.assert_not_called()
    desktop_demo.export_mp4.assert_not_called()


def test_export_scales_only_oversized_video_frames(tmp_path, monkeypatch):
    frames = [
        (0.0, Image.new("RGB", (3840, 2160))),
        (0.1, Image.new("RGB", (1280, 720))),
    ]
    recorder = MagicMock(spec=Recorder)
    recorder.frames = frames
    recorder.saved_stills = []
    monkeypatch.setattr(desktop_demo, "export_gif", MagicMock())
    monkeypatch.setattr(desktop_demo, "export_mp4", MagicMock())
    demo = DemoSpec(
        id=1,
        name="demo",
        formats=("gif", "mp4"),
        width=1920,
        height=1080,
        scale_to_window_size=True,
    )

    desktop_demo._export(demo, recorder, tmp_path)

    for exporter in (desktop_demo.export_gif, desktop_demo.export_mp4):
        images = exporter.call_args.args[0]
        assert [image.size for image in images] == [(1920, 1080), (1280, 720)]


def test_export_leaves_frames_unchanged_when_scaling_is_off(tmp_path, monkeypatch):
    recorder = MagicMock(spec=Recorder)
    recorder.frames = [(0.0, Image.new("RGB", (3840, 2160)))]
    recorder.saved_stills = []
    monkeypatch.setattr(desktop_demo, "export_gif", MagicMock())

    desktop_demo._export(DemoSpec(id=1, name="demo"), recorder, tmp_path)

    images = desktop_demo.export_gif.call_args.args[0]
    assert images[0].size == (3840, 2160)
