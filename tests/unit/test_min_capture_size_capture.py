"""Tests for minimum capture size checks on saved images and exports."""

from io import BytesIO
from unittest.mock import MagicMock

from PIL import Image

from screenshot_tool import desktop_demo
from screenshot_tool.capture import WindowCapture
from screenshot_tool.config import DemoSpec
from screenshot_tool.recorder import Recorder


def test_capture_still_keeps_undersized_image_and_reports_failure(tmp_path, monkeypatch):
    recorder = Recorder(1, 10, tmp_path, min_size=(1280, 768))
    monkeypatch.setattr(
        WindowCapture,
        "capture_window",
        lambda _hwnd: Image.new("RGB", (1024, 600)),
    )

    assert not recorder.capture_still("home")
    assert (tmp_path / "home.png").exists()
    assert len(recorder.size_errors) == 1
    assert "home" in recorder.size_errors[0]


def test_capture_still_at_minimum_passes(tmp_path, monkeypatch):
    recorder = Recorder(1, 10, tmp_path, min_size=(1280, 768))
    monkeypatch.setattr(
        WindowCapture,
        "capture_window",
        lambda _hwnd: Image.new("RGB", (1280, 768)),
    )

    assert recorder.capture_still("home")
    assert recorder.size_errors == []


def test_capture_still_without_minimum_remains_opt_in(tmp_path, monkeypatch):
    recorder = Recorder(1, 10, tmp_path)
    monkeypatch.setattr(
        WindowCapture,
        "capture_window",
        lambda _hwnd: Image.new("RGB", (16, 12)),
    )

    assert recorder.capture_still("tiny")
    assert recorder.size_errors == []


def test_capture_checks_dimensions_after_crop_and_fit(tmp_path, monkeypatch):
    recorder = Recorder(1, 10, tmp_path, crop=(0, 30, 0, 0), min_size=(1280, 768))
    monkeypatch.setattr(
        WindowCapture,
        "capture_window",
        lambda _hwnd: Image.new("RGB", (1300, 800)),
    )

    assert not recorder.capture_still("cropped")
    with Image.open(tmp_path / "cropped.png") as image:
        assert image.size == (1270, 800)


def test_uploaded_still_records_undersized_png(tmp_path):
    recorder = Recorder(1, 10, tmp_path, min_size=(1280, 768))
    buffer = BytesIO()
    Image.new("RGB", (1024, 600)).save(buffer, format="PNG")

    recorder.save_uploaded_still("uploaded", buffer.getvalue())

    assert (tmp_path / "uploaded.png").exists()
    assert len(recorder.size_errors) == 1
    assert "uploaded" in recorder.size_errors[0]


def test_invalid_uploaded_bytes_are_saved_and_report_unverifiable_size(tmp_path):
    recorder = Recorder(1, 10, tmp_path, min_size=(1280, 768))

    recorder.save_uploaded_still("invalid", b"not a PNG")

    assert (tmp_path / "invalid.png").read_bytes() == b"not a PNG"
    assert len(recorder.size_errors) == 1
    assert "invalid" in recorder.size_errors[0]


def test_pending_still_records_size_shortfall(tmp_path):
    recorder = Recorder(1, 10, tmp_path, min_size=(1280, 768))
    recorder.request_still("pending")

    recorder._save_pending_stills(Image.new("RGB", (1024, 600)))

    assert (tmp_path / "pending.png").exists()
    assert len(recorder.size_errors) == 1


def test_export_checks_fitted_video_frames_and_still_runs(tmp_path, monkeypatch):
    recorder = MagicMock(spec=Recorder)
    recorder.frames = [(0.0, Image.new("RGB", (1024, 600)))]
    recorder.saved_stills = []
    monkeypatch.setattr(desktop_demo, "export_gif", MagicMock())
    demo = DemoSpec(id=1, name="demo", formats=("gif",), min_capture_size=(1280, 768))

    assert not desktop_demo._export(demo, recorder, tmp_path)
    desktop_demo.export_gif.assert_called_once()


def test_export_passes_at_minimum_and_without_minimum(tmp_path, monkeypatch):
    recorder = MagicMock(spec=Recorder)
    recorder.frames = [(0.0, Image.new("RGB", (1280, 768)))]
    recorder.saved_stills = []
    monkeypatch.setattr(desktop_demo, "export_gif", MagicMock())
    demo = DemoSpec(id=1, name="demo", formats=("gif",), min_capture_size=(1280, 768))

    assert desktop_demo._export(demo, recorder, tmp_path)

    no_minimum = DemoSpec(id=1, name="demo", formats=("gif",))
    assert desktop_demo._export(no_minimum, recorder, tmp_path)
