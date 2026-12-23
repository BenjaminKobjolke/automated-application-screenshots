"""Config of a demo's video recorder: the ``recorder`` and ``audio`` keys."""

from pathlib import Path

from .config_errors import _fail
from .config_models import DemoSpec

_RECORDERS = ("frames", "ffmpeg")


def _parse_recorder(config_path: Path, data: dict) -> tuple[str, Path | None]:
    """A demo's recorder and its optional narration file (relative to the config)."""
    name = data["name"]
    recorder = data.get("recorder", DemoSpec.recorder)
    if recorder not in _RECORDERS:
        _fail(config_path, f"demo '{name}' recorder must be one of: {', '.join(_RECORDERS)}")
    raw_audio = data.get("audio")
    if raw_audio is None:
        return recorder, None
    if recorder != "ffmpeg" or not isinstance(raw_audio, str):
        _fail(config_path, f"demo '{name}' audio needs a file path and recorder \"ffmpeg\"")
    audio = Path(raw_audio)
    if not audio.is_absolute():
        audio = (config_path.parent / audio).resolve()
    if not audio.is_file():
        _fail(config_path, f"demo '{name}' audio file not found: {audio}")
    return recorder, audio


def _check_ffmpeg_demos(config_path: Path, demos: tuple[DemoSpec, ...], launch_mode: bool) -> None:
    """The ffmpeg recorder writes one mp4 exactly as recorded; refuse the rest."""
    for demo in demos:
        if demo.recorder != "ffmpeg":
            continue
        if not launch_mode:
            _fail(config_path, f"demo '{demo.name}' recorder \"ffmpeg\" needs a 'launch' section")
        unsupported = (
            "mp4" not in demo.formats
            or "gif" in demo.formats
            or demo.fps <= 0
            or any(demo.crop)
            or demo.scale_to_window_size
            or demo.min_capture_size is not None
        )
        if unsupported:
            _fail(
                config_path,
                f"demo '{demo.name}' recorder \"ffmpeg\" needs formats with \"mp4\" and "
                f"without \"gif\", a positive fps, and no crop, scale_to_window_size or min_capture_size",
            )
