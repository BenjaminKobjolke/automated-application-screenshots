"""Typed configuration and target-derived values for live Flutter sessions."""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, NoReturn

EMULATOR_GPU_MODES = frozenset(
    {"auto", "host", "swiftshader_indirect", "angle_indirect", "guest"}
)


class LiveTarget(Enum):
    """Device family that receives the Flutter application."""

    WINDOWS = "windows"
    ANDROID_EMULATOR = "android_emulator"
    IOS_SIMULATOR = "ios_simulator"


@dataclass(frozen=True)
class LiveSettings:
    """Settings needed to start and connect a live Flutter app."""

    target: LiveTarget
    port: int
    avd: str | None = None
    devices: dict[str, str] = field(default_factory=dict)
    headless: bool = False
    gpu: str | None = None
    flutter: tuple[str, ...] = ("flutter",)
    run_args: tuple[str, ...] = ()
    project_dir: Path = Path(".")
    app_settings: dict[str, Any] = field(default_factory=dict)
    start_timeout: int | float = 600
    # Exact UDID or unique name of the iOS Simulator for the ios_simulator target.
    simulator: str | None = None


_LIVE_KEYS = {
    "target",
    "avd",
    "devices",
    "headless",
    "gpu",
    "port",
    "flutter",
    "run_args",
    "project_dir",
    "app_settings",
    "start_timeout",
    "simulator",
}


def _fail(config_path: Path, message: str) -> NoReturn:
    raise SystemExit(f"ERROR: Config {config_path}: {message}")


def _string_list(
    config_path: Path, data: dict[str, Any], key: str, default: list[str]
) -> tuple[str, ...]:
    value = data.get(key, default)
    is_non_empty_string_list = (
        isinstance(value, list) and bool(value) and all(isinstance(item, str) for item in value)
    )
    if not is_non_empty_string_list:
        _fail(config_path, f"live.{key} must be a non-empty list of strings")
    return tuple(value)


def _is_valid_port(port: Any) -> bool:
    if isinstance(port, bool) or not isinstance(port, int):
        return False
    return 1 <= port <= 65535


def _run_args(config_path: Path, data: dict[str, Any]) -> tuple[str, ...]:
    value = data.get("run_args", [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        _fail(config_path, "live.run_args must be a list of strings")
    return tuple(value)


def _gpu_mode(config_path: Path, data: dict[str, Any]) -> str | None:
    gpu = data.get("gpu")
    if gpu is None:
        return None
    if not isinstance(gpu, str) or gpu not in EMULATOR_GPU_MODES:
        modes = ", ".join(sorted(EMULATOR_GPU_MODES))
        _fail(config_path, f"live.gpu must be one of: {modes}")
    return gpu


def _live_target(config_path: Path, data: dict[str, Any]) -> LiveTarget:
    try:
        return LiveTarget(data.get("target"))
    except (ValueError, TypeError):
        _fail(config_path, "live.target must be 'windows', 'android_emulator' or 'ios_simulator'")


def _simulator(config_path: Path, data: dict[str, Any], target: LiveTarget) -> str | None:
    simulator = data.get("simulator")
    if simulator is not None and (not isinstance(simulator, str) or not simulator.strip()):
        _fail(config_path, "live.simulator must be a non-empty string when provided")
    if target is LiveTarget.IOS_SIMULATOR and simulator is None:
        _fail(config_path, "live.simulator (exact UDID or name) is required for ios_simulator")
    return simulator


def _live_port(config_path: Path, data: dict[str, Any]) -> int:
    port = data.get("port")
    if not _is_valid_port(port):
        _fail(config_path, "live.port must be an integer from 1 to 65535")
    return port


def parse_live(config_path: Path, data: Any) -> LiveSettings:
    """Validate a live config section and resolve its app directory."""
    if not isinstance(data, dict):
        _fail(config_path, "live must be an object")
    unknown = set(data) - _LIVE_KEYS
    if unknown:
        _fail(config_path, f"live has unknown option(s): {', '.join(sorted(unknown))}")

    target = _live_target(config_path, data)

    port = _live_port(config_path, data)

    avd = data.get("avd")
    if avd is not None and (not isinstance(avd, str) or not avd):
        _fail(config_path, "live.avd must be a non-empty string when provided")
    devices = data.get("devices", {})
    if not isinstance(devices, dict) or any(
        not isinstance(name, str) or not name or not isinstance(device_avd, str) or not device_avd
        for name, device_avd in devices.items()
    ):
        _fail(config_path, "live.devices must map device names to AVD names")
    headless = data.get("headless", False)
    if not isinstance(headless, bool):
        _fail(config_path, "live.headless must be a boolean")
    gpu = _gpu_mode(config_path, data)

    raw_project_dir = data.get("project_dir", ".")
    if not isinstance(raw_project_dir, str) or not raw_project_dir:
        _fail(config_path, "live.project_dir must be a non-empty string")
    project_dir = Path(raw_project_dir)
    if not project_dir.is_absolute():
        project_dir = config_path.parent / project_dir

    app_settings = data.get("app_settings", {})
    if not isinstance(app_settings, dict):
        _fail(config_path, "live.app_settings must be an object")

    start_timeout = data.get("start_timeout", 600)
    is_positive_timeout = (
        not isinstance(start_timeout, bool)
        and isinstance(start_timeout, (int, float))
        and start_timeout > 0
    )
    if not is_positive_timeout:
        _fail(config_path, "live.start_timeout must be a positive number of seconds")

    return LiveSettings(
        simulator=_simulator(config_path, data, target),
        target=target,
        port=port,
        avd=avd,
        devices=devices,
        headless=headless,
        gpu=gpu,
        flutter=_string_list(config_path, data, "flutter", ["flutter"]),
        run_args=_run_args(config_path, data),
        project_dir=project_dir.resolve(),
        app_settings=app_settings,
        start_timeout=start_timeout,
    )


def automation_host(target: LiveTarget, port: int) -> str:
    """Derive the host address the app uses to reach the tool.

    Emulator loopback relies on adb reverse so the automation link survives airplane mode.
    """
    if not _is_valid_port(port):
        raise ValueError("port must be an integer from 1 to 65535")
    hosts = {
        LiveTarget.WINDOWS: "127.0.0.1",
        LiveTarget.ANDROID_EMULATOR: "127.0.0.1",
        # The simulator shares the Mac's network stack, so loopback reaches the tool directly.
        LiveTarget.IOS_SIMULATOR: "127.0.0.1",
    }
    try:
        host = hosts[target]
    except KeyError as error:
        raise ValueError(f"unsupported live target: {target!r}") from error
    return f"{host}:{port}"


def device_id(target: LiveTarget, device_serial: str | None = None) -> str:
    """Return Flutter's device id: the emulator serial or the simulator UDID."""
    if target is LiveTarget.WINDOWS:
        return "windows"
    if device_serial:
        return device_serial
    raise ValueError(f"a device serial or UDID is required for {target.value}")
