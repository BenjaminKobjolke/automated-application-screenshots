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


def _reject_non_launch_minimum_size(config_path: Path, demos: tuple[DemoSpec, ...]) -> None:
    if any(demo.min_capture_size is not None for demo in demos):
        _fail(config_path, f"{_MIN_SIZE_KEY} is only supported for launch demos")


def _validate_web_demos(config_path: Path, demos: tuple[DemoSpec, ...]) -> None:
    _reject_non_launch_minimum_size(config_path, demos)
    for demo in demos:
        if not isinstance(demo.path, str) or not demo.path.startswith("/"):
            _fail(config_path, f"demo '{demo.name}' path must start with '/'")
        if (demo.width is None) != (demo.height is None):
            _fail(config_path, f"web demo '{demo.name}' must set both width and height")


def _parse_network_mode(
    config_path: Path, data: dict, demos: tuple[DemoSpec, ...]
) -> NetworkSettings:
    _reject_non_launch_minimum_size(config_path, demos)
    return _parse_network(config_path, data)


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
    min_size_default = _parse_min_size(config_path, data.get(_MIN_SIZE_KEY), "top-level")
    demos = tuple(
        _parse_demo(config_path, demo, scale_default, min_size_default) for demo in data["demos"]
    )
    mode = modes[0]
    _check_ffmpeg_demos(config_path, demos, launch_mode=mode == "launch")
    if mode == "web":
        _validate_web_demos(config_path, demos)
        return None, None, demos
    if mode == "network":
        return None, _parse_network_mode(config_path, data["network"], demos), demos
    return _parse_launch_mode(config_path, data["launch"], demos), None, demos


def _validate_launch_scaling(config_path: Path, demos: tuple[DemoSpec, ...]) -> None:
    missing_scale_size = [
        demo.name
        for demo in demos
        if demo.scale_to_window_size and (demo.width is None or demo.height is None)
    ]
    if missing_scale_size:
        _fail(
            config_path,
            f"{_SCALE_KEY} needs 'width' and 'height' on demo(s): {', '.join(missing_scale_size)}",
        )


def _validate_launch_minimum_size(config_path: Path, demos: tuple[DemoSpec, ...]) -> None:
    oversized_minimum = []
    for demo in demos:
        minimum_size = demo.min_capture_size
        if minimum_size is None:
            continue
        output_size = demo.max_output_size
        if output_size is not None and any(
            minimum > output for minimum, output in zip(minimum_size, output_size, strict=True)
        ):
            oversized_minimum.append(demo.name)
    if oversized_minimum:
        _fail(
            config_path,
            f"{_MIN_SIZE_KEY} cannot exceed scaled output size for demo(s): "
            f"{', '.join(oversized_minimum)}",
        )


def _validate_launch_placeholders(
    config_path: Path, command: tuple[str, ...], demos: tuple[DemoSpec, ...]
) -> None:
    command_text = " ".join(command)
    for placeholder, dimension in (("{width}", "width"), ("{height}", "height")):
        if placeholder not in command_text:
            continue
        unsized = [demo.name for demo in demos if getattr(demo, dimension) is None]
        if unsized:
            _fail(
                config_path,
                f"launch.command uses {placeholder} but demo(s) missing '{dimension}': "
                f"{', '.join(unsized)}",
            )


def _parse_launch_mode(
    config_path: Path, data: dict, demos: tuple[DemoSpec, ...]
) -> LaunchSettings:
    launch = _parse_launch(config_path, data)
    _validate_launch_scaling(config_path, demos)
    _validate_launch_minimum_size(config_path, demos)
    _validate_launch_placeholders(config_path, launch.command, demos)
    return launch
