"""Coordinate a Flutter process and its app-side automation connection."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from .android_emulator import AndroidEmulator
from .demo_protocol import DemoEvent
from .demo_server import DemoServer, ScreenInfo
from .emulator_claim import EmulatorClaim
from .flutter_daemon import FlutterDaemon
from .ios_simulator import SimulatorInventory
from .ios_simulator_device import SimulatorDeviceControl
from .live_app_link import LiveAppLink
from .live_config import LiveSettings, LiveTarget, device_id
from .live_external_types import ExternalAttachment, ExternalAttachRequest
from .live_gesture import GestureRequest, build_gesture_payload
from .live_input import InputKind, InputRequest, build_input_payload
from .live_session_capture import capture_session_shot
from .live_session_external import attach_external_app
from .live_session_ios import open_simulator
from .live_session_workflows import (
    prepare_device,
    reattach_session,
    refresh_emulator_after_flutter,
    relaunch_session,
    reload_session,
    start_flutter_app,
    track_app_package,
)
from .live_system_window import SystemWindow
from .live_types import (
    LiveError,
    ReattachOutcome,
    ReloadOutcome,
    ReloadResult,
    ShotOrientation,
    ShotRequest,
    ShotTheme,
)

_COMMAND_TIMEOUT = 60.0
_REATTACH_PROBE_TIMEOUT = 10.0

__all__ = ["LiveError", "LiveSession", "ReattachOutcome", "ReloadOutcome", "ReloadResult",
           "ShotOrientation", "ShotRequest", "ShotTheme"]


class LiveSession:
    """Own the app connection, Flutter process, and optional emulator lifecycle."""

    def __init__(
        self,
        settings: LiveSettings,
        server: DemoServer | None = None,
        daemon: FlutterDaemon | None = None,
        emulator: AndroidEmulator | None = None,
        log_dir: Path | None = None,
        claim: EmulatorClaim | None = None,
        simulators: SimulatorInventory | None = None,
    ) -> None:
        self.settings = settings
        self.server = server if server is not None else DemoServer(port=settings.port)
        self.daemon = daemon if daemon is not None else FlutterDaemon(settings)
        self.app_link = LiveAppLink(self.server, self.daemon)
        self.emulator: AndroidEmulator | None
        if emulator is not None:
            self.emulator = emulator
        elif settings.target is LiveTarget.ANDROID_EMULATOR:
            self.emulator = AndroidEmulator(log_dir=log_dir, claim=claim)
        else:
            self.emulator = None
        self._simulators = simulators if simulators is not None else SimulatorInventory()
        self.simulator: SimulatorDeviceControl | None = None
        self._simulator_booted_here = False
        self._device: str | None = None
        self._started = False
        self._external = False
        self._system_window: SystemWindow | None = None

    def start(self) -> str:
        """Start or reuse the device, launch Flutter, and reset the connected app."""
        if self._started:
            raise LiveError("live session is already started")
        try:
            if self.settings.target is LiveTarget.ANDROID_EMULATOR:
                assert self.emulator is not None
                serial = self.emulator.ensure(
                    self.settings.avd,
                    self.settings.headless,
                    float(self.settings.start_timeout),
                    self.settings.gpu,
                )
                self._device = device_id(self.settings.target, serial)
            elif self.settings.target is LiveTarget.IOS_SIMULATOR:
                self.simulator, self._simulator_booted_here = open_simulator(
                    self.settings, self._simulators
                )
                self._device = device_id(self.settings.target, self.simulator.udid)
            else:
                self._device = device_id(self.settings.target)
            prepare_device(self.settings, self.emulator)
            start_flutter_app(self.daemon, self.settings, self._device)
            refresh_emulator_after_flutter(self.settings, self.emulator)
            self.app_link.accept_and_reset(self.settings, float(self.settings.start_timeout))
            self._track_app_package()
            self._started = True
            return self._device
        except Exception as error:
            output = self.daemon.output
            self.stop()
            if isinstance(error, LiveError):
                raise
            raise LiveError(f"live start failed: {error}", output) from error

    def reload(self) -> ReloadResult:
        """Hot reload, falling back to hot restart and then a new Flutter run."""
        self._require_started()
        if self._external:
            raise LiveError("reload is unavailable in external mode; use reattach to resume Flutter")
        return reload_session(self, _COMMAND_TIMEOUT)

    def reattach(self) -> ReattachOutcome:
        """Reconnect to the app, relaunching Flutter when its process was killed."""
        self._require_started()
        self._leave_external_mode()
        return reattach_session(self, _REATTACH_PROBE_TIMEOUT)

    def reattach_external(self, request: ExternalAttachRequest) -> ExternalAttachment:
        """Connect to a running Android app while preserving its current state."""
        self._require_started()
        return attach_external_app(self, request)

    def screens(self) -> tuple[ScreenInfo, ...]:
        """Ask the app for its registered screens."""
        self._require_started()
        event = self.app_link.request(
            {"command": "list_screens"}, "screens", _COMMAND_TIMEOUT
        )
        return event.screens or ()

    def device_state(self) -> str | None:
        """Describe the Android emulator when this session has one."""
        if self.settings.target is not LiveTarget.ANDROID_EMULATOR or self.emulator is None:
            return None
        return self.emulator.device_state()

    def reset(self, app_settings: dict[str, Any] | None) -> None:
        """Reset the app and optionally replace settings used by later reconnects."""
        self._require_started()
        if app_settings is not None:
            self.settings = replace(self.settings, app_settings=app_settings)
        self.app_link.request(
            {"command": "reset", "settings": self.settings.app_settings},
            "reset_done",
            _COMMAND_TIMEOUT,
        )

    def gesture(self, request: GestureRequest) -> None:
        """Send one gesture to the app and wait for it to settle."""
        self._require_started()
        if self._system_window_in_front():
            assert self._system_window is not None
            self._system_window.gesture(request)
            return
        self.app_link.request(build_gesture_payload(request), "gestured", _COMMAND_TIMEOUT)

    def send_input(self, request: InputRequest) -> DemoEvent:
        """Send one text or key command to the app and return its typed reply."""
        self._require_started()
        if self._system_window_in_front():
            if request.kind is InputKind.TAP_TEXT:
                assert self._system_window is not None
                return self._system_window.tap_text(request)
            raise LiveError("input is not available while a system window is in front")
        return self.app_link.request(
            build_input_payload(request), request.kind.reply_event, _COMMAND_TIMEOUT
        )

    def shot(self, request: ShotRequest) -> Path:
        """Capture a named screen or the current app state and save its PNG."""
        return capture_session_shot(self, request, _COMMAND_TIMEOUT)

    def home(self) -> None:
        """Show Android's home screen on the selected emulator."""
        self._require_started()
        if self.settings.target is not LiveTarget.ANDROID_EMULATOR:
            raise LiveError("home requires the android_emulator target")
        assert self.emulator is not None
        self.emulator.device_screen().home()

    def stop(self) -> None:
        """Close the connection and stop only processes owned by this session."""
        try:
            if self._external:
                # The daemon already exited. Close the connector before device cleanup.
                self.server.close()
            else:
                self.daemon.stop()
        finally:
            try:
                if self.emulator is not None:
                    self.emulator.stop()
            finally:
                if not self._external:
                    self.server.close()
                self._leave_external_mode()
                self._started = False
                self._system_window = None
                self._shutdown_owned_simulator()

    def _leave_external_mode(self) -> None:
        self._external = False
        self.app_link.daemon = self.daemon

    def _shutdown_owned_simulator(self) -> None:
        """Shut down the simulator only when this session booted it."""
        simulator, owned = self.simulator, self._simulator_booted_here
        self.simulator, self._simulator_booted_here = None, False
        if simulator is not None and owned:
            simulator.shutdown()

    def _track_app_package(self) -> None:
        """Remember the connected app package for later foreground checks."""
        self._system_window = track_app_package(self.settings, self.emulator)

    def _system_window_in_front(self) -> bool:
        """Check whether a non-app Android activity currently owns the display."""
        return self._system_window is not None and self._system_window.in_front()

    def _require_started(self) -> None:
        if not self._started:
            raise LiveError("live session is not started")

    def _relaunch(self, previous_output: str) -> ReloadResult:
        return relaunch_session(self, previous_output)
