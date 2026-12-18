"""The native-vs-app frame agreement check."""

import io
from pathlib import Path

from PIL import Image, ImageDraw

from screenshot_tool.native_frame_check import (
    MAX_CELL_DIFFERENCE,
    MAX_MEAN_DIFFERENCE,
    compare_frames,
)

APP_SIZE = (402, 874)
NATIVE_SIZE = (1206, 2622)


def _app_frame() -> Image.Image:
    frame = Image.new("RGB", APP_SIZE, (240, 240, 236))
    draw = ImageDraw.Draw(frame)
    draw.rectangle((20, 120, 380, 280), fill=(0, 200, 210))
    draw.rectangle((20, 320, 380, 480), fill=(30, 30, 30))
    return frame


def _png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _native(tmp_path: Path, image: Image.Image) -> Path:
    path = tmp_path / "native.png"
    image.save(path)
    return path


def test_upscaled_native_capture_of_the_same_frame_matches(tmp_path: Path):
    native = _app_frame().resize(NATIVE_SIZE, Image.Resampling.BICUBIC)
    agreement = compare_frames(_native(tmp_path, native), _png_bytes(_app_frame()))
    assert agreement.matches
    assert agreement.native_size == NATIVE_SIZE
    assert agreement.app_size == APP_SIZE


def test_status_bar_and_home_indicator_bands_are_ignored(tmp_path: Path):
    native = _app_frame().resize(NATIVE_SIZE, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(native)
    draw.rectangle((0, 0, NATIVE_SIZE[0], 150), fill=(0, 0, 0))  # status bar
    draw.rectangle((0, NATIVE_SIZE[1] - 90, NATIVE_SIZE[0], NATIVE_SIZE[1]), fill=(0, 0, 0))
    assert compare_frames(_native(tmp_path, native), _png_bytes(_app_frame())).matches


def test_a_covering_sheet_does_not_match(tmp_path: Path):
    native = _app_frame().resize(NATIVE_SIZE, Image.Resampling.BICUBIC)
    ImageDraw.Draw(native).rectangle((0, 900, NATIVE_SIZE[0], NATIVE_SIZE[1]), fill=(255, 255, 255))
    agreement = compare_frames(_native(tmp_path, native), _png_bytes(_app_frame()))
    assert agreement.mean_difference > MAX_MEAN_DIFFERENCE
    assert not agreement.matches


def test_different_aspect_ratio_never_matches(tmp_path: Path):
    native = _app_frame().resize((2064, 2752), Image.Resampling.BICUBIC)
    agreement = compare_frames(_native(tmp_path, native), _png_bytes(_app_frame()))
    assert agreement.mean_difference == 255.0
    assert not agreement.matches


def test_a_small_banner_that_barely_moves_the_mean_is_rejected(tmp_path: Path):
    native = _app_frame().resize(NATIVE_SIZE, Image.Resampling.BICUBIC)
    top, bottom = int(NATIVE_SIZE[1] * 0.08), int(NATIVE_SIZE[1] * 0.12)
    ImageDraw.Draw(native).rectangle((0, top, NATIVE_SIZE[0], bottom), fill=(90, 90, 255))
    agreement = compare_frames(_native(tmp_path, native), _png_bytes(_app_frame()))
    assert agreement.mean_difference <= MAX_MEAN_DIFFERENCE
    assert agreement.worst_cell > MAX_CELL_DIFFERENCE
    assert not agreement.matches
