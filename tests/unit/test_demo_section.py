"""Characterize demo section results and the order of its validation errors."""

from pathlib import Path

import pytest

from screenshot_tool.config_models import (
    ACCEPT_TIMEOUT_S,
    DemoSpec,
    LaunchSettings,
    NetworkSettings,
)
from screenshot_tool.demo_section import _parse_demo_section

_APP_COMMAND = ["app.exe"]
_SIZED_COMMAND = [*_APP_COMMAND, "--width={width}", "--height={height}"]
_LAUNCH_SETTINGS = LaunchSettings(command=tuple(_APP_COMMAND), cwd=None)
_HOME = {"id": 2, "name": "home"}
_LATER = {"id": 1, "name": "later"}
_SIZE = {"width": 640, "height": 480}
_MINIMUM = {"min_capture_size": _SIZE}
_SCALED = {**_SIZE, "scale_to_window_size": True}
_EXCLUSIVE_ERROR = "'demos' requires exactly one of a 'launch', 'network' or 'web' section"
_MINIMUM_MODE_ERROR = "min_capture_size is only supported for launch demos"
_PORT_ERROR = "network.port must be an integer"
_TIMEOUT_ERROR = "network.accept_timeout must be a positive number of seconds"
_PATH_ERROR = "demo 'home' path must start with '/'"
_DIMENSIONS_ERROR = "web demo 'home' must set both width and height"
_SCALING_ERROR = "scale_to_window_size needs 'width' and 'height' on demo(s): "
_MINIMUM_BOUNDS_ERROR = "min_capture_size cannot exceed scaled output size for demo(s): "


@pytest.fixture
def config_path(tmp_path: Path) -> Path:
    return tmp_path / "demo config.json"


def _assert_error(config_path: Path, data: dict, message: str) -> None:
    with pytest.raises(SystemExit) as exc_info:
        _parse_demo_section(config_path, data)
    assert str(exc_info.value) == f"ERROR: Config {config_path}: {message}"


def test_missing_demos_skips_mode_and_default_validation(config_path: Path) -> None:
    data = {"launch": {}, "network": {}, "scale_to_window_size": "invalid"}
    assert _parse_demo_section(config_path, data) == (None, None, ())


@pytest.mark.parametrize(
    ("mode", "sections", "expected"),
    [
        ("web", {}, (None, None, ())),
        ("network", {"port": 0}, (None, NetworkSettings(port=0), ())),
        ("launch", {"command": _APP_COMMAND}, (_LAUNCH_SETTINGS, None, ())),
    ],
)
def test_empty_demos_preserves_mode_settings(
    config_path: Path, mode: str, sections: dict, expected: tuple
) -> None:
    assert _parse_demo_section(config_path, {mode: sections, "demos": []}) == expected


@pytest.mark.parametrize(
    "modes",
    [
        (),
        ("web", "network"),
        ("web", "launch"),
        ("network", "launch"),
        ("web", "network", "launch"),
    ],
)
def test_empty_demos_requires_exactly_one_mode(config_path: Path, modes: tuple[str, ...]) -> None:
    _assert_error(config_path, {**{mode: {} for mode in modes}, "demos": []}, _EXCLUSIVE_ERROR)


def test_web_preserves_demo_order_and_defaults(config_path: Path) -> None:
    data = {"web": {}, "demos": [_HOME, {**_LATER, "path": "/review", **_SIZE}]}

    assert _parse_demo_section(config_path, data) == (
        None,
        None,
        (DemoSpec(id=2, name="home"), DemoSpec(id=1, name="later", path="/review", **_SIZE)),
    )


@pytest.mark.parametrize("path", [None, 42, "", "relative"])
def test_web_rejects_invalid_paths(config_path: Path, path: object) -> None:
    _assert_error(config_path, {"web": {}, "demos": [{**_HOME, "path": path}]}, _PATH_ERROR)


@pytest.mark.parametrize("dimension", ["width", "height"])
def test_web_requires_paired_dimensions(config_path: Path, dimension: str) -> None:
    _assert_error(config_path, {"web": {}, "demos": [{**_HOME, dimension: 640}]}, _DIMENSIONS_ERROR)


@pytest.mark.parametrize("mode", ["web", "network"])
def test_non_launch_mode_rejects_minimum_size(config_path: Path, mode: str) -> None:
    data = {mode: {"port": 0} if mode == "network" else {}, "demos": [{**_HOME, **_MINIMUM}]}
    _assert_error(config_path, data, _MINIMUM_MODE_ERROR)


@pytest.mark.parametrize(
    ("network", "expected"),
    [
        ({"port": -1}, NetworkSettings(port=-1, accept_timeout=ACCEPT_TIMEOUT_S)),
        ({"port": True, "accept_timeout": 2}, NetworkSettings(port=True, accept_timeout=2.0)),
        ({"port": 0, "accept_timeout": 1.5}, NetworkSettings(port=0, accept_timeout=1.5)),
    ],
)
def test_network_returns_existing_port_and_timeout_values(
    config_path: Path, network: dict, expected: NetworkSettings
) -> None:
    launch, settings, demos = _parse_demo_section(
        config_path, {"network": network, "demos": [_HOME]}
    )

    assert (launch, settings, demos) == (None, expected, (DemoSpec(id=2, name="home"),))
    assert settings is not None
    assert type(settings.port) is type(expected.port)
    assert type(settings.accept_timeout) is float


@pytest.mark.parametrize("network", [None, {}, {"port": "9000"}, {"port": 9000.0}])
def test_network_rejects_non_integer_ports(config_path: Path, network: object) -> None:
    _assert_error(config_path, {"network": network, "demos": []}, _PORT_ERROR)


@pytest.mark.parametrize("timeout", [True, "2", None, 0, -1])
def test_network_rejects_invalid_timeouts(config_path: Path, timeout: object) -> None:
    data = {"network": {"port": 0, "accept_timeout": timeout}, "demos": []}
    _assert_error(config_path, data, _TIMEOUT_ERROR)


@pytest.mark.parametrize(
    ("scaled", "minimum"),
    [(True, (320, 240)), (True, (640, 480)), (False, (800, 600))],
)
def test_launch_accepts_minimum_sizes_within_scaled_output_or_without_scaling(
    config_path: Path, scaled: bool, minimum: tuple[int, int]
) -> None:
    data = {
        "launch": {"command": _SIZED_COMMAND, "env": {"DEMO_ID": "{demo_id}"}},
        "scale_to_window_size": scaled,
        "min_capture_size": dict(zip(_SIZE, minimum, strict=True)),
        "demos": [{**_HOME, **_SIZE}],
    }

    assert _parse_demo_section(config_path, data) == (
        LaunchSettings(tuple(_SIZED_COMMAND), cwd=None, env=(("DEMO_ID", "{demo_id}"),)),
        None,
        (
            DemoSpec(
                id=2, name="home", **_SIZE, scale_to_window_size=scaled, min_capture_size=minimum
            ),
        ),
    )


def test_launch_reports_missing_scaled_dimensions_in_demo_order(config_path: Path) -> None:
    data = {
        "launch": {"command": _APP_COMMAND},
        "scale_to_window_size": True,
        "demos": [{**_HOME, "height": 480}, {**_LATER, "width": 640}],
    }
    _assert_error(config_path, data, _SCALING_ERROR + "home, later")


def test_launch_reports_minimum_exceeding_either_axis_in_demo_order(config_path: Path) -> None:
    data = {
        "launch": {"command": _APP_COMMAND},
        "demos": [
            {**_HOME, **_SCALED, "min_capture_size": {**_SIZE, "width": 641}},
            {**_LATER, **_SCALED, "min_capture_size": {**_SIZE, "height": 481}},
        ],
    }
    _assert_error(config_path, data, _MINIMUM_BOUNDS_ERROR + "home, later")


@pytest.mark.parametrize(
    ("command", "dimensions"),
    [
        (_APP_COMMAND, {}),
        ([*_APP_COMMAND, "{width}"], {"width": 640}),
        ([*_APP_COMMAND, "{height}"], {"height": 480}),
        (_SIZED_COMMAND, _SIZE),
    ],
)
def test_launch_requires_only_dimensions_used_by_placeholders(
    config_path: Path, command: list[str], dimensions: dict[str, int]
) -> None:
    data = {"launch": {"command": command}, "demos": [{**_HOME, **dimensions}]}
    assert _parse_demo_section(config_path, data) == (
        LaunchSettings(command=tuple(command), cwd=None),
        None,
        (DemoSpec(id=2, name="home", **dimensions),),
    )


@pytest.mark.parametrize("dimension", ["width", "height"])
def test_launch_reports_missing_placeholder_dimensions_in_demo_order(
    config_path: Path, dimension: str
) -> None:
    placeholder = "{" + dimension + "}"
    data = {"launch": {"command": [*_APP_COMMAND, placeholder]}, "demos": [_HOME, _LATER]}
    message = f"launch.command uses {placeholder} but demo(s) missing '{dimension}': home, later"
    _assert_error(config_path, data, message)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"demos": [{}], "scale_to_window_size": None}, _EXCLUSIVE_ERROR),
        (
            {"launch": {}, "demos": [{}], "scale_to_window_size": None, "min_capture_size": []},
            "top-level scale_to_window_size must be a boolean",
        ),
        (
            {"network": {}, "demos": [{}], "min_capture_size": []},
            "top-level min_capture_size must be an object or null",
        ),
        (
            {"web": {}, "demos": [{**_HOME, "recorder": "ffmpeg", "path": ""}, {}]},
            "each demo needs an integer 'id'",
        ),
        (
            {"web": {}, "demos": [{**_HOME, "recorder": "ffmpeg", "path": "", **_MINIMUM}]},
            "demo 'home' recorder \"ffmpeg\" needs a 'launch' section",
        ),
        (
            {"web": {}, "demos": [{**_HOME, "path": "", "width": 640}, {**_LATER, **_MINIMUM}]},
            _MINIMUM_MODE_ERROR,
        ),
        ({"web": {}, "demos": [{**_HOME, "path": "", "width": 640}]}, _PATH_ERROR),
        (
            {"web": {}, "demos": [{**_HOME, "width": 640}, {**_LATER, "path": ""}]},
            _DIMENSIONS_ERROR,
        ),
        (
            {"network": {"port": "", "accept_timeout": 0}, "demos": [_HOME], **_MINIMUM},
            _MINIMUM_MODE_ERROR,
        ),
        (
            {"launch": {"env": []}, "demos": [{**_HOME, "scale_to_window_size": True}]},
            "launch.command must be a non-empty list of strings",
        ),
        (
            {
                "launch": {"command": _APP_COMMAND, "env": []},
                "demos": [{**_HOME, "scale_to_window_size": True}],
            },
            "launch.env must be an object of NAME -> value",
        ),
        (
            {
                "launch": {"command": _SIZED_COMMAND},
                "demos": [
                    {**_HOME, "scale_to_window_size": True},
                    {**_LATER, **_SCALED, "min_capture_size": {**_SIZE, "width": 641}},
                ],
            },
            _SCALING_ERROR + "home",
        ),
        (
            {
                "launch": {"command": _SIZED_COMMAND},
                "demos": [
                    {**_HOME, **_SCALED, "min_capture_size": {**_SIZE, "width": 641}},
                    _LATER,
                ],
            },
            _MINIMUM_BOUNDS_ERROR + "home",
        ),
        (
            {"launch": {"command": [*_APP_COMMAND, "{height}", "{width}"]}, "demos": [_HOME]},
            "launch.command uses {width} but demo(s) missing 'width': home",
        ),
    ],
    ids=[
        "exclusivity-before-defaults",
        "scale-default-before-minimum-default",
        "minimum-default-before-demos",
        "all-demos-before-recorder",
        "recorder-before-web-validation",
        "web-minimum-before-path",
        "web-path-before-dimensions",
        "earlier-web-demo-before-later-web-demo",
        "network-minimum-before-port-and-timeout",
        "launch-command-before-env-and-scaling",
        "launch-env-before-scaling",
        "launch-scaling-before-minimum-bounds-and-placeholders",
        "launch-minimum-bounds-before-placeholders",
        "width-before-height-regardless-of-command-order",
    ],
)
def test_first_error_when_multiple_values_are_invalid(
    config_path: Path, data: dict, message: str
) -> None:
    _assert_error(config_path, data, message)
