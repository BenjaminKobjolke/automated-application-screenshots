"""Check that a native simulator capture shows the app frame the connector rendered.

The connector renders its own (logical-size) frame of the Flutter view; the simulator
capture shows what is really on the display. Comparing them catches a permission sheet,
a system alert, the home screen or a stale frame in the native capture, which a file
check alone cannot see. The status bar and home indicator exist only natively, so the
top and bottom bands are left out.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

TOP_BAND = 0.07
BOTTOM_BAND = 0.04
# Mean absolute RGB difference (0-255) that still counts as the same frame. Scaling and
# antialiasing between logical and native resolution stay well below this; a sheet or
# another screen is far above it.
MAX_MEAN_DIFFERENCE = 12.0
# The same, for the worst cell of a coarse grid: a banner or toast over a small part of the
# screen hardly moves the mean but differs strongly in its cells.
GRID = (12, 24)
MAX_CELL_DIFFERENCE = 40.0


@dataclass(frozen=True)
class FrameAgreement:
    """How closely a native capture matches the connector's own frame."""

    mean_difference: float
    native_size: tuple[int, int]
    app_size: tuple[int, int]
    worst_cell: float = 0.0

    @property
    def matches(self) -> bool:
        """Whether the two frames show the same content."""
        return (
            self.mean_difference <= MAX_MEAN_DIFFERENCE and self.worst_cell <= MAX_CELL_DIFFERENCE
        )


def compare_frames(native_png: Path, app_png: bytes) -> FrameAgreement:
    """Compare the native capture with the connector frame on their shared area."""
    with Image.open(native_png) as native_file, Image.open(io.BytesIO(app_png)) as app_file:
        native = native_file.convert("RGB")
        app = app_file.convert("RGB")
    native_size = native.size
    if abs(_aspect(native.size) - _aspect(app.size)) > 0.02:
        return FrameAgreement(255.0, native_size, app.size, 255.0)
    scaled = native.resize(app.size, Image.Resampling.LANCZOS)
    top = int(app.size[1] * TOP_BAND)
    bottom = app.size[1] - int(app.size[1] * BOTTOM_BAND)
    box = (0, top, app.size[0], bottom)
    difference = ImageChops.difference(scaled.crop(box), app.crop(box)).convert("L")
    mean = ImageStat.Stat(difference).mean[0]
    cells = difference.resize(GRID, Image.Resampling.BOX)
    _lowest, highest = cells.getextrema()  # an "L" image: (min, max) as numbers
    worst = float(highest)  # type: ignore[arg-type]
    return FrameAgreement(round(mean, 2), native_size, app.size, round(worst, 2))


def _aspect(size: tuple[int, int]) -> float:
    return size[0] / size[1]
