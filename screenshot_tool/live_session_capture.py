"""Coordinate screenshot capture across the app and Android system windows."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from typing import Protocol

from .android_emulator import AndroidEmulator
from .live_config import LiveTarget
from .ios_simulator_device import SimulatorDeviceControl
from .live_session_android_recovery import capture_named_android_shot
from .live_session_ios import capture_ios_shot
from .live_session_workflows import (
    LiveSessionWorkflowHost,
    capture_shot,
    recover_named_android_shot,
)
from .live_system_window import SystemWindow
from .live_types import (
    LiveConnectionLost,
    LiveError,
    LiveFlutterExited,
    ShotOrientation,
    ShotRequest,
)


class LiveSessionShotHost(LiveSessionWorkflowHost, Protocol):
    """Session state needed to capture a screenshot."""

    _system_window: SystemWindow | None
    emulator: AndroidEmulator | None
    simulator: SimulatorDeviceControl | None

    def _require_started(self) -> None: ...

    def _system_window_in_front(self) -> bool: ...


def capture_session_shot(
    session: LiveSessionShotHost,
    request: ShotRequest,
    command_timeout: float,
) -> Path:
    """Capture a screenshot, applying orientation and reconnect recovery."""
    session._require_started()
    if (
        request.orientation is not None
        and session.settings.target is not LiveTarget.ANDROID_EMULATOR
    ):
        raise LiveError("orientation requires the android_emulator target")
    if session.settings.target is LiveTarget.IOS_SIMULATOR:
        if session.simulator is None:
            raise LiveError("the ios_simulator session has no simulator")
        return capture_ios_shot(session.app_link, session.simulator, request, session.settings)

    try:
        rotation = nullcontext()
        if request.orientation is not None:
            assert session.emulator is not None
            rotation = session.emulator.rotation().locked(
                request.orientation is ShotOrientation.LANDSCAPE,
                command_timeout,
            )
        with rotation:
            if (
                request.screen is not None
                and session.settings.target is LiveTarget.ANDROID_EMULATOR
            ):
                return capture_named_android_shot(
                    session, request, command_timeout, capture_shot
                )
            if session._system_window_in_front():
                assert session._system_window is not None
                return session._system_window.shot(request)
            return capture_shot(session.app_link, request, command_timeout)
    except (LiveConnectionLost, LiveFlutterExited) as error:
        if (
            request.screen is None
            or session.settings.target is not LiveTarget.ANDROID_EMULATOR
        ):
            raise
        return recover_named_android_shot(session, request, error, command_timeout)
    except TimeoutError as error:
        raise LiveError(str(error)) from error
