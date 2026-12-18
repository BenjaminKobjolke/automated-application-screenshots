"""Drive one installed app on an iOS Simulator and capture named scenes natively.

Per scene the app navigates and settles (connector ``navigate``), the visible text is
checked against the scene's expected strings, the connector renders its own frame (which
also proves the app is in the foreground), and only then the simulator display is
captured. The native capture must agree with the connector frame, so a system sheet, the
home screen or a stale frame fails the scene instead of passing as a screenshot.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from .demo_server import DemoServer
from .ios_simulator_device import SimulatorDeviceControl
from .live_app_link import LiveAppLink
from .live_config import LiveSettings, LiveTarget
from .live_input import InputRequest, build_input_payload
from .live_types import LiveError
from .native_frame_check import FrameAgreement, compare_frames

_COMMAND_TIMEOUT_S = 60.0
_APP_FRAME_PIXEL_RATIO = 1.0


@dataclass(frozen=True)
class SceneRequest:
    """One named app screen to capture and the text that proves it is showing."""

    scene: str
    screen: str
    expected_text: tuple[str, ...] = ()
    section: str | None = None


@dataclass(frozen=True)
class SceneCapture:
    """Evidence for one native capture."""

    path: Path
    agreement: FrameAgreement
    matched_text: tuple[str, ...]


@dataclass(frozen=True)
class AppLaunch:
    """What to install and how to start it for one locale."""

    app_bundle: Path
    bundle_id: str
    launch_args: tuple[str, ...] = ()
    app_settings: Mapping[str, Any] = field(default_factory=dict)
    connect_timeout: float = 180.0


class LaunchedApp:
    """An app process started by simctl, watched by its process id."""

    def __init__(self, pid: int) -> None:
        self.pid = pid

    @property
    def output(self) -> str:
        """Launched apps have no build output to attach to errors."""
        return ""

    def is_running(self) -> bool:
        """Simulator apps run as host processes, so the pid is checked directly."""
        return psutil.pid_exists(self.pid)


class IosAppSession:
    """Owns one app installation and connection on one simulator."""

    def __init__(self, device: SimulatorDeviceControl, server: DemoServer) -> None:
        self._device = device
        self._server = server
        self._link: LiveAppLink | None = None
        self._bundle_id: str | None = None
        self._app_settings: dict[str, Any] = {}

    @property
    def device(self) -> SimulatorDeviceControl:
        """The simulator this session drives."""
        return self._device

    def start(self, launch: AppLaunch) -> None:
        """Reinstall the app (fresh data container), launch it and accept its connection.

        The server is already bound, so the app's first connection reaches this run.
        """
        self._device.terminate(launch.bundle_id)
        self._device.uninstall(launch.bundle_id)
        self._device.install(launch.app_bundle)
        self._bundle_id = launch.bundle_id
        self._app_settings = dict(launch.app_settings)
        pid = self._device.launch(launch.bundle_id, launch.launch_args)
        self._link = LiveAppLink(self._server, LaunchedApp(pid))
        settings = LiveSettings(
            target=LiveTarget.IOS_SIMULATOR,
            port=self._server.port,
            app_settings=dict(launch.app_settings),
        )
        self._link.accept_and_reset(settings, launch.connect_timeout)

    def screens(self) -> tuple[str, ...]:
        """Names of the screens the app registered for live navigation."""
        event = self._require_link().request(
            {"command": "list_screens"}, "screens", _COMMAND_TIMEOUT_S
        )
        return tuple(screen.name for screen in event.screens or ())

    def capture(self, request: SceneRequest, target: Path) -> SceneCapture:
        """Navigate, verify text, render the app frame, then capture natively."""
        return capture_native_scene(
            self._require_link(),
            self._device,
            request.scene,
            target,
            navigate=self._navigate(request),
            expected_text=request.expected_text,
        )

    def show(self, request: SceneRequest) -> tuple[str, ...]:
        """Navigate to a scene and check its text, without capturing (for videos)."""
        link = self._require_link()
        link.request(self._navigate(request), "navigated", _COMMAND_TIMEOUT_S)
        return _check_text(link, request.scene, request.expected_text)

    def act(
        self, request: InputRequest, expected_text: Sequence[str] = (), timeout: float = 10.0
    ) -> None:
        """Send one real input (tap, type, key) and wait until ``expected_text`` is visible."""
        link = self._require_link()
        link.request(build_input_payload(request), request.kind.reply_event, _COMMAND_TIMEOUT_S)
        if not expected_text:
            return
        deadline = time.monotonic() + timeout
        while True:
            event = link.request({"command": "read_text"}, "visible_text", _COMMAND_TIMEOUT_S)
            visible = [entry.text for entry in event.entries or ()]
            missing = [text for text in expected_text if not _shown(text, visible)]
            if not missing:
                return
            if time.monotonic() >= deadline:
                raise LiveError(
                    f"after {request.kind.value} {request.text or request.key!r}, "
                    f"{', '.join(missing)} did not appear"
                )
            time.sleep(0.3)

    def stop(self) -> None:
        """Close the connection and stop the app this session launched."""
        self._link = None
        if self._bundle_id is not None:
            self._device.terminate(self._bundle_id)
            self._bundle_id = None

    def _navigate(self, request: SceneRequest) -> dict[str, object]:
        # The connector prepares the session on every navigation from these settings.
        navigate: dict[str, object] = {
            "command": "navigate",
            "screen": request.screen,
            "settings": self._app_settings,
        }
        if request.section is not None:
            navigate["section"] = request.section
        return navigate

    def _require_link(self) -> LiveAppLink:
        if self._link is None:
            raise LiveError("the app is not connected")
        return self._link


def _shown(text: str, visible: Sequence[str]) -> bool:
    return any(text in entry for entry in visible)


def capture_native_scene(
    link: LiveAppLink,
    device: SimulatorDeviceControl,
    scene: str,
    target: Path,
    navigate: Mapping[str, object] | None = None,
    expected_text: Sequence[str] = (),
) -> SceneCapture:
    """Capture the simulator display once the app shows and has rendered ``scene``.

    Shared by batch capture and live ``shot`` on the ios_simulator target.
    """
    if navigate is not None:
        link.request(dict(navigate), "navigated", _COMMAND_TIMEOUT_S)
    matched = _check_text(link, scene, expected_text)
    frame = link.request(
        {"command": "screenshot", "name": scene, "pixel_ratio": _APP_FRAME_PIXEL_RATIO},
        "screenshot",
        _COMMAND_TIMEOUT_S,
    )
    if frame.png is None:
        raise LiveError(f"app returned no frame for scene {scene!r}")
    # Checked in a sibling first: a rejected capture must not replace an earlier good one.
    checking = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.checking.png")
    try:
        device.screenshot(checking)
        agreement = compare_frames(checking, frame.png)
        if not agreement.matches:
            raise LiveError(
                f"native capture of {scene!r} does not show the app frame "
                f"(mean difference {agreement.mean_difference}); a system sheet, alert or "
                "another app is probably in front"
            )
        os.replace(checking, target)
    finally:
        checking.unlink(missing_ok=True)
    return SceneCapture(target, agreement, matched)


def _check_text(link: LiveAppLink, scene: str, expected: Sequence[str]) -> tuple[str, ...]:
    if not expected:
        return ()
    event = link.request({"command": "read_text"}, "visible_text", _COMMAND_TIMEOUT_S)
    visible = [entry.text for entry in event.entries or ()]
    missing = [text for text in expected if not _shown(text, visible)]
    if missing:
        raise LiveError(
            f"scene {scene!r} does not show expected text {missing}; visible: {visible[:25]}"
        )
    return tuple(expected)
