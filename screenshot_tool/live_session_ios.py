"""iOS Simulator pieces of a live session: device ownership and native shots."""

from __future__ import annotations

from pathlib import Path

from .ios_app_session import capture_native_scene
from .ios_simulator import SimulatorInventory
from .ios_simulator_device import SimulatorDeviceControl
from .live_app_link import LiveAppLink
from .live_config import LiveSettings
from .live_types import LiveError, ShotRequest, build_navigation_payload

_CURRENT_SCENE = "current"


def open_simulator(
    settings: LiveSettings, inventory: SimulatorInventory
) -> tuple[SimulatorDeviceControl, bool]:
    """Resolve the configured simulator exactly and boot it when needed.

    Returns:
        The device control and whether this call booted it (and so owns its shutdown).
    """
    if settings.simulator is None:
        raise LiveError("live.simulator is required for the ios_simulator target")
    control = SimulatorDeviceControl(inventory.resolve(settings.simulator), inventory.run)
    return control, control.boot(float(settings.start_timeout))


def capture_ios_shot(
    app_link: LiveAppLink,
    simulator: SimulatorDeviceControl,
    request: ShotRequest,
    settings: LiveSettings,
) -> Path:
    """Save a native simulator capture of the requested (or current) app state."""
    if request.full:
        raise LiveError(
            "full-length captures are app renders, not display captures; "
            "they are not available on ios_simulator"
        )
    if request.theme is not None:
        app_link.request({"command": "set_theme", "theme": request.theme.value}, "theme_set", 60.0)
    navigate = None
    if request.screen is not None:
        # The connector prepares the session on every navigation from these settings.
        navigate = {**build_navigation_payload(request), "settings": settings.app_settings}
    capture = capture_native_scene(
        app_link,
        simulator,
        request.screen or _CURRENT_SCENE,
        Path(request.out),
        navigate=navigate,
    )
    return capture.path
