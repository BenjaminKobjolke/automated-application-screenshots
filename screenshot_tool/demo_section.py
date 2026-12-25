"""Validate and assemble the top-level demo configuration section."""

from pathlib import Path

from .config_errors import _fail
from .config_models import ACCEPT_TIMEOUT_S, DemoSpec, LaunchSettings, NetworkSettings
from .demo_config import (
    _MIN_SIZE_KEY,
    _SCALE_KEY,
    _is_number,
    _parse_demo,
    _parse_launch,
    _parse_min_size,
    _parse_scale_flag,
)
from .recorder_config import _check_ffmpeg_demos


def _parse_network(config_path: Path, data: dict) -> NetworkSettings:
    if not isinstance(data, dict) or not isinstance(data.get("port"), int):
        _fail(config_path, "network.port must be an integer")
    timeout = data.get("accept_timeout", ACCEPT_TIMEOUT_S)
    if not _is_number(timeout) or timeout <= 0:
        _fail(config_path, "network.accept_timeout must be a positive number of seconds")
    return NetworkSettings(port=data["port"], accept_timeout=float(timeout))


def _parse_demo_section(
    config_path: Path, data: dict
) -> tuple[LaunchSettings | None, NetworkSettings | None, tuple[DemoSpec, ...]]:
    if "demos" not in data:
        return None, None, ()
    modes = [mode for mode in ("launch", "network", "web") if mode in data]
    if len(modes) != 1:
        _fail(
            config_path,
            "'demos' requires exactly one of a 'launch', 'network' or 'web' section",
        )
    scale_default = _parse_scale_flag(config_path, data.get(_SCALE_KEY, False), "top-level")
    min_size_default = _parse_min_size(
        config_path, data.get(_MIN_SIZE_KEY), "top-level"
    )
    demos = tuple(
        _parse_demo(config_path, demo, scale_default, min_size_default)
        for demo in data["demos"]
    )
    _check_ffmpeg_demos(config_path, demos, launch_mode=modes[0] == "launch")
    if modes[0] == "web":
        if any(demo.min_capture_size is not None for demo in demos):
            _fail(config_path, f"{_MIN_SIZE_KEY} is only supported for launch demos")
        for demo in demos:
            if not isinstance(demo.path, str) or not demo.path.startswith("/"):
                _fail(config_path, f"demo '{demo.name}' path must start with '/'")
            if (demo.width is None) != (demo.height is None):
                _fail(config_path, f"web demo '{demo.name}' must set both width and height")
        return None, None, demos
    if "network" in data:
        if any(demo.min_capture_size is not None for demo in demos):
            _fail(config_path, f"{_MIN_SIZE_KEY} is only supported for launch demos")
        return None, _parse_network(config_path, data["network"]), demos
    launch = _parse_launch(config_path, data["launch"])

    missing_scale_size = [
        demo.name
        for demo in demos
        if demo.scale_to_window_size and (demo.width is None or demo.height is None)
    ]
    if missing_scale_size:
        _fail(
            config_path,
            f"{_SCALE_KEY} needs 'width' and 'height' on demo(s): "
            f"{', '.join(missing_scale_size)}",
        )

    oversized_minimum = [
        demo.name
        for demo in demos
        if demo.min_capture_size is not None
        and demo.max_output_size is not None
        and any(
            minimum > output
            for minimum, output in zip(demo.min_capture_size, demo.max_output_size, strict=True)
        )
    ]
    if oversized_minimum:
        _fail(
            config_path,
            f"{_MIN_SIZE_KEY} cannot exceed scaled output size for demo(s): "
            f"{', '.join(oversized_minimum)}",
        )

    # A {width}/{height} placeholder in the command needs a size on every demo
    command_text = " ".join(launch.command)
    for placeholder, attr in (("{width}", "width"), ("{height}", "height")):
        if placeholder in command_text:
            unsized = [d.name for d in demos if getattr(d, attr) is None]
            if unsized:
                _fail(
                    config_path,
                    f"launch.command uses {placeholder} but demo(s) missing '{attr}': "
                    f"{', '.join(unsized)}",
                )
    return launch, None, demos
