"""Workflow helpers for reloading and capturing a live Flutter session."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from .android_emulator import AndroidEmulator
from .app_logger import AppLogger
from .flutter_daemon import FlutterDaemon
from .live_app_link import _POLL_SECONDS, LiveAppLink
from .live_config import LiveSettings, LiveTarget, device_id
from .live_session_android_recovery import capture_named_android_shot
from .live_system_window import SystemWindow
from .live_types import (
    LiveConnectionLost,
    LiveError,
    LiveEventTimeout,
    LiveFlutterExited,
    ReattachOutcome,
    ReloadOutcome,
    ReloadResult,
    ShotRequest,
    build_navigation_payload,
    build_screenshot_payload,
)

_EXIT_GRACE_SECONDS = 0.5
_UNRESPONSIVE_MESSAGE = "Flutter app stopped responding to hot reload and hot restart"
_START_TIMEOUT_MESSAGE = "Flutter did not report app.started before timeout"
_START_EXITED_MESSAGE = "Flutter exited before reporting app.started"


class LiveSessionWorkflowHost(Protocol):
    """Session state and callbacks used by reload workflows."""

    settings: LiveSettings
    daemon: FlutterDaemon
    app_link: LiveAppLink
    emulator: AndroidEmulator | None
    _device: str | None
    _system_window: SystemWindow | None

    def _track_app_package(self) -> None: ...

    def _relaunch(self, previous_output: str) -> ReloadResult: ...


def reload_session(session: LiveSessionWorkflowHost, command_timeout: float) -> ReloadResult:
    """Hot reload, falling back to restart and then a new Flutter run."""
    output_before = session.daemon.output
    hot_reload = session.daemon.restart(full=False, timeout=command_timeout)
    if hot_reload.success:
        return ReloadResult(ReloadOutcome.RELOADED, hot_reload.message)

    if _wait_for_daemon_exit(session.daemon.is_running):
        return relaunch_session(session, output_before)

    hot_restart = session.daemon.restart(full=True, timeout=command_timeout)
    if hot_restart.success:
        try:
            session.app_link.accept_and_reset(session.settings, command_timeout)
        except LiveError as error:
            return ReloadResult(ReloadOutcome.FAILED, error.message, error.output)
        return ReloadResult(ReloadOutcome.RESTARTED, hot_restart.message)

    if not session.daemon.is_running():
        return relaunch_session(session, output_before)

    if hot_restart.timed_out:
        output = new_output(output_before, session.daemon.output)
        session.daemon.stop()
        return ReloadResult(ReloadOutcome.UNRESPONSIVE, _UNRESPONSIVE_MESSAGE, output)

    message = hot_restart.message or hot_reload.message or "Flutter restart failed"
    return ReloadResult(
        ReloadOutcome.COMPILE_ERROR,
        message,
        new_output(output_before, session.daemon.output),
    )


def relaunch_session(session: LiveSessionWorkflowHost, previous_output: str) -> ReloadResult:
    """Start a fresh Flutter process after its previous process exits."""
    try:
        assert session._device is not None
        prepare_device(session.settings, session.emulator)
        start_flutter_app(session.daemon, session.settings, session._device)
        refresh_emulator_after_flutter(session.settings, session.emulator)
        session.app_link.accept_and_reset(session.settings, float(session.settings.start_timeout))
        session._track_app_package()
    except Exception as error:
        return ReloadResult(
            ReloadOutcome.COMPILE_ERROR,
            str(error),
            session.daemon.output or previous_output,
        )
    return ReloadResult(ReloadOutcome.RELAUNCHED, "Flutter app relaunched")


def relaunch_or_raise(session: LiveSessionWorkflowHost) -> None:
    """Relaunch Flutter on the session's device, raising when it does not come back."""
    result = session._relaunch(session.daemon.output)
    if result.outcome is not ReloadOutcome.RELAUNCHED:
        raise LiveError(result.message or "Flutter app could not be relaunched", result.output)


def reattach_session(session: LiveSessionWorkflowHost, probe_timeout: float) -> ReattachOutcome:
    """Keep a responsive app, otherwise relaunch Flutter on the same device."""
    if session.daemon.is_running():
        try:
            session.app_link.request({"command": "list_screens"}, "screens", probe_timeout)
            return ReattachOutcome.CONNECTED
        except (LiveConnectionLost, LiveFlutterExited, LiveEventTimeout) as error:
            AppLogger.warning(f"Reattach probe failed, relaunching Flutter: {error.message}")
            session.daemon.stop()
    relaunch_or_raise(session)
    return ReattachOutcome.RELAUNCHED


def new_output(previous: str, current: str) -> str:
    """Return only output added since a previous Flutter command."""
    if current.startswith(previous):
        return current[len(previous) :].strip()
    return current


def _wait_for_daemon_exit(is_running: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + _EXIT_GRACE_SECONDS
    while is_running() and time.monotonic() < deadline:
        time.sleep(_POLL_SECONDS)
    return not is_running()


def start_flutter_app(daemon: FlutterDaemon, settings: LiveSettings, device: str) -> None:
    """Start Flutter and wait for app.started, retrying once if Flutter exits early."""
    deadline = time.monotonic() + float(settings.start_timeout)
    daemon.start(device)
    if _wait_for_started_or_timeout(daemon, deadline, ""):
        return
    output = daemon.output
    if time.monotonic() < deadline:
        AppLogger.warning("Flutter exited before reporting app.started; retrying the start once")
        daemon.stop()
        daemon.start(device)
        if _wait_for_started_or_timeout(daemon, deadline, output):
            return
        output = _join_output(output, daemon.output)
    raise LiveError(_START_EXITED_MESSAGE, output)


def _wait_for_started_or_timeout(daemon: FlutterDaemon, deadline: float, earlier_output: str) -> bool:
    """True once started; raise the timeout error while Flutter still runs; False when it exited."""
    if daemon.wait_for_started(max(0.0, deadline - time.monotonic())):
        return True
    if daemon.is_running():
        raise LiveError(_START_TIMEOUT_MESSAGE, _join_output(earlier_output, daemon.output))
    return False


def _join_output(earlier: str, current: str) -> str:
    return f"{earlier}\n{current}" if earlier else current


def prepare_device(settings: LiveSettings, emulator: AndroidEmulator | None) -> None:
    """Apply the emulator-side port mapping required by the selected target."""
    if settings.target is LiveTarget.ANDROID_EMULATOR:
        assert emulator is not None
        emulator.reverse_port(settings.port)


def refresh_emulator_after_flutter(
    settings: LiveSettings, emulator: AndroidEmulator | None
) -> None:
    """Wake the selected emulator after Flutter's potentially long startup."""
    if settings.target is LiveTarget.ANDROID_EMULATOR:
        assert emulator is not None
        emulator.wake_and_dismiss()


def capture_shot(
    app_link: LiveAppLink,
    request: ShotRequest,
    command_timeout: float,
    completed: set[str] | None = None,
) -> Path:
    """Ask the connected app to navigate and save the requested screenshot."""
    completed = completed if completed is not None else set()
    if request.theme is not None and "theme" not in completed:
        app_link.request(
            {"command": "set_theme", "theme": request.theme.value},
            "theme_set",
            command_timeout,
        )
        completed.add("theme")
    if request.screen is not None and "navigation" not in completed:
        app_link.request(
            build_navigation_payload(request), expected="navigated", timeout=command_timeout
        )
        completed.add("navigation")
    event = app_link.request(
        build_screenshot_payload(request), expected="screenshot", timeout=command_timeout
    )
    if event.png is None:
        screen = repr(request.screen) if request.screen is not None else "the current state"
        raise LiveError(f"app returned no PNG for {screen}")
    return request.save_png(event.png)


def recover_named_android_shot(
    session: LiveSessionWorkflowHost,
    request: ShotRequest,
    error: LiveConnectionLost | LiveFlutterExited,
    command_timeout: float,
) -> Path:
    """Reconnect once when a named Android screenshot loses its Flutter connection."""
    assert session.emulator is not None
    device_state = session.emulator.device_state()
    AppLogger.warning(f"Android device lost during shot: {device_state}; relaunching once")
    try:
        serial = session.emulator.ensure(
            session.settings.avd,
            session.settings.headless,
            float(session.settings.start_timeout),
            session.settings.gpu,
        )
        session._device = device_id(session.settings.target, serial)
        relaunch_or_raise(session)
        return capture_named_android_shot(session, request, command_timeout, capture_shot)
    except Exception as recovery_error:
        state = session.emulator.device_state()
        raise LiveError(
            f"Android shot recovery failed ({state}): {recovery_error}",
            getattr(recovery_error, "output", session.daemon.output),
        ) from error


def track_app_package(settings: LiveSettings, emulator: AndroidEmulator | None) -> SystemWindow | None:
    """Create system-window routing for the foreground Android app when known."""
    if settings.target is not LiveTarget.ANDROID_EMULATOR:
        return None
    assert emulator is not None
    try:
        screen = emulator.device_screen()
        lock_state = screen.device_lock_state()
        if lock_state.locked is True:
            AppLogger.warning(
                "Android keyguard is still showing after Flutter startup; "
                "not recording a package behind the lock screen"
            )
            return None
        app_package = screen.foreground_package()
    except Exception as error:
        AppLogger.warning(f"Could not record Android app package for system-window routing: {error}")
        return None
    if app_package is None:
        AppLogger.warning(
            "Could not record Android app package for system-window routing; "
            "keeping app-only capture behavior"
        )
        return None
    return SystemWindow(screen, app_package)
