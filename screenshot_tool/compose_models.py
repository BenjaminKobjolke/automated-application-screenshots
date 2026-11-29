"""Models shared by composition configuration and artifact builders."""

from dataclasses import dataclass
from typing import Any

_FIT_KNOBS = {
    "tour": ("crf", "width", "fps"),
    "stills_gif": ("lossy", "colors", "width"),
    "mp4_gif": ("lossy", "colors", "fps", "width"),
}


@dataclass(frozen=True)
class ComposeStep:
    """One post-recording artifact: what to join, how, and how big it may be."""

    type: str
    output: str
    # Inputs: a demo group (every matching demo, in id order) or one demo name.
    group: str | None = None
    demo: str | None = None
    # Type-specific encoder settings (width, fps, colors, hold, captions...).
    options: tuple[tuple[str, Any], ...] = ()
    # Size budget in bytes, and the knobs the search may move to reach it.
    # Anything not in fit is a constraint. Empty fit = check and warn only.
    max_size: int | None = None
    fit: tuple[str, ...] | None = None
    on_miss: str = "warn"

    @property
    def settings(self) -> dict[str, Any]:
        """The options as a plain dict, for the encoder."""
        return dict(self.options)

    @property
    def fit_knobs(self) -> tuple[str, ...]:
        """The knobs the size search may move, defaulted per step type."""
        return _FIT_KNOBS[self.type] if self.fit is None else self.fit
