"""Restore the connected Android app before capturing a named screen."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .android_device_lock import DeviceLockState
from .android_emulator import AndroidEmulator
from .device_screen import DeviceScreen
from .live_app_link import LiveAppLink
from .live_system_window import SystemWindow
from .live_types import LiveError, ShotRequest

_RESTORE_POLL_SECONDS = 0.25
_OBSERVATION_ERROR_LIMIT = 240
_OBSERVATION_ERROR_COUNT = 8


@dataclass(frozen=True)
class RecoveryObservations:
    """Device facts collected during the bounded restore attempt."""

    package: str | None = None
    foreground: str | None = None
    lock_state: DeviceLockState | None = None
    device_identity: str | None = None
    errors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Keep every retained observation error bounded at its source."""
        object.__setattr__(
            self,
            "errors",
            tuple(error[:_OBSERVATION_ERROR_LIMIT] for error in self.errors[:_OBSERVATION_ERROR_COUNT]),
        )


class AndroidShotRecoveryHost(Protocol):
    """Live-session state needed to recover an Android named screenshot."""

    app_link: LiveAppLink
    emulator: AndroidEmulator | None
    _system_window: SystemWindow | None


def capture_named_android_shot(
    session: AndroidShotRecoveryHost,
    request: ShotRequest,
    command_timeout: float,
    capture: Callable[[LiveAppLink, ShotRequest, float, set[str]], Path],
) -> Path:
    """Restore a locked or unfocused device once, then capture through the app connector."""
    started = time.monotonic()
    caller_deadline = started + command_timeout
    recovery_deadline: float | None = None
    restore_started = time.monotonic()
    recovery_observations = _restore_tracked_app(
        session, timeout=min(30.0, max(0.0, caller_deadline - restore_started))
    )
    if recovery_observations is not None:
        recovery_deadline = min(caller_deadline, restore_started + 30.0)
    completed: set[str] = set()
    deadline = recovery_deadline or caller_deadline
    _require_recovery_time(session, deadline, None, recovery_observations)
    attempts = 1
    try:
        return capture(session.app_link, request, deadline - time.monotonic(), completed)
    except LiveError as error:
        if not _is_inactive_lifecycle_error(error.message):
            raise
        if recovery_deadline is None:
            recovery_deadline = min(caller_deadline, time.monotonic() + 30.0)
        deadline = recovery_deadline
        if recovery_observations is None:
            recovery_observations = _restore_tracked_app(
                session, error.message, max(0.0, deadline - time.monotonic())
            )
        lifecycle_message = error.message
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _recovery_error(
                    session, lifecycle_message,
                    "the app remained inactive until the recovery deadline",
                    recovery_observations or RecoveryObservations(),
                    failed_phase="connector capture",
                    capture_attempts=attempts,
                    elapsed_seconds=time.monotonic() - started,
                ) from error
            time.sleep(min(_RESTORE_POLL_SECONDS, remaining))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                continue
            try:
                attempts += 1
                return capture(session.app_link, request, remaining, completed)
            except LiveError as retry_error:
                if not _is_inactive_lifecycle_error(retry_error.message):
                    raise
                lifecycle_message = retry_error.message


def _require_recovery_time(
    session: AndroidShotRecoveryHost,
    deadline: float,
    lifecycle_message: str | None,
    observations: RecoveryObservations | None,
) -> None:
    """Prevent a connector request from starting after the shared deadline."""
    if deadline - time.monotonic() <= 0:
        raise _recovery_error(
            session,
            lifecycle_message,
            "the recovery deadline expired before the connector request",
            observations,
        )


def _restore_tracked_app(
    session: AndroidShotRecoveryHost,
    lifecycle_message: str | None = None,
    timeout: float = 30.0,
) -> RecoveryObservations | None:
    """Restore the selected device once when it is locked, unfocused, or app-inactive."""
    deadline = time.monotonic() + min(timeout, 30.0)
    window = session._system_window
    package = window.app_package if window is not None else None
    screen = _device_screen(session)
    if screen is None:
        if lifecycle_message is not None:
            raise _recovery_error(session, lifecycle_message, "Android device controls are unavailable", RecoveryObservations(package))
        return None

    foreground: str | None = None
    lock_state: DeviceLockState | None = None
    observation_errors: list[str] = []
    try:
        lock_state = screen.device_lock_state(
            timeout=min(_remaining_restore_time(deadline), 5.0)
        )
    except Exception as error:
        if lifecycle_message is None:
            return None
        observation_errors.append(f"lock state: {error}")
    try:
        foreground = screen.foreground_package(timeout=_remaining_restore_time(deadline))
    except Exception as error:
        if lifecycle_message is None and lock_state is not None and lock_state.locked is not True:
            return None
        observation_errors.append(f"foreground package: {error}")

    needs_restore = (
        lifecycle_message is not None
        or (lock_state is not None and lock_state.locked is True)
        or (package is not None and foreground != package)
    )
    if not needs_restore:
        return None

    try:
        screen.wake_and_dismiss(timeout=_remaining_restore_time(deadline))
        if package is not None:
            screen.launch_app(package, timeout=_remaining_restore_time(deadline))
        last_lock_state = lock_state
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                last_lock_state = screen.device_lock_state(timeout=min(remaining, 5.0))
            except Exception as error:
                observation_errors.append(f"lock state: {error}")
            foreground = screen.foreground_package(timeout=_remaining_restore_time(deadline))
            if last_lock_state is not None and last_lock_state.locked is True:
                raise _recovery_error(
                    session,
                    lifecycle_message,
                    "keyguard remains showing after wake and dismiss",
                    _observations(session, package, foreground, last_lock_state, observation_errors),
                )
            if package is None or foreground == package:
                return _observations(session, package, foreground, last_lock_state, observation_errors)
            time.sleep(min(_RESTORE_POLL_SECONDS, max(0, deadline - time.monotonic())))
        reason = (
            "lock state is unreadable after wake and dismiss; inspect Android power and policy output"
            if last_lock_state.locked is None
            else "Android did not resume the connected app"
        )
        raise _recovery_error(
            session, lifecycle_message, reason, _observations(session, package, foreground, last_lock_state, observation_errors)
        )
    except LiveError as error:
        if error.message.startswith("Android named shot recovery failed:"):
            raise
        raise _recovery_error(
            session, lifecycle_message, str(error), _observations(session, package, foreground, lock_state, [*observation_errors, str(error)])
        ) from error
    except Exception as error:
        raise _recovery_error(
            session, lifecycle_message, str(error), _observations(session, package, foreground, lock_state, [*observation_errors, str(error)])
        ) from error


def _device_screen(session: AndroidShotRecoveryHost) -> DeviceScreen | None:
    """Return controls for the emulator selected by this session, when available."""
    if session._system_window is not None:
        return session._system_window.device_controls()
    if session.emulator is not None:
        try:
            return session.emulator.device_screen()
        except Exception:
            return None
    return None


def _remaining_restore_time(deadline: float) -> float:
    """Return the one restore operation's remaining budget or fail at its deadline."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise LiveError("Android named shot restoration exceeded its deadline")
    return remaining


def _is_inactive_lifecycle_error(message: str) -> bool:
    """Identify app lifecycle errors that a foreground restore can fix."""
    normalized = message.casefold()
    return "background" in normalized or (
        "lifecycle" in normalized and any(state in normalized for state in ("inactive", "paused"))
    )


def _recovery_error(
    session: AndroidShotRecoveryHost,
    lifecycle_message: str | None,
    reason: str,
    observations: RecoveryObservations | None = None,
    *,
    failed_phase: str = "device restore",
    capture_attempts: int = 0,
    elapsed_seconds: float = 0.0,
) -> LiveError:
    """Format only observations collected by the bounded recovery operation."""
    window = session._system_window
    observations = observations or RecoveryObservations()
    package = observations.package if observations.package is not None else (window.app_package if window is not None else None)
    observed = observations.foreground
    lock_state = observations.lock_state
    if lock_state is None or lock_state.locked is None:
        lock_description = "lock state unreadable"
        if lock_state is not None and lock_state.error:
            lock_description += f" ({lock_state.error[:_OBSERVATION_ERROR_LIMIT]})"
    elif lock_state.locked:
        lock_description = "keyguard showing or device asleep"
    else:
        lock_description = "device awake and keyguard clear"
    if lock_state is not None and lock_state.locked is True:
        remedy = "; unlock the emulator and retry"
    elif lock_state is None or lock_state.locked is None:
        remedy = "; inspect Android power and window policy output, then retry"
    else:
        remedy = "; relaunch the app and retry the named capture"
    identity = f"device={observations.device_identity or 'unknown'}; "
    return LiveError(
        "Android named shot recovery failed: "
        f"{reason[:_OBSERVATION_ERROR_LIMIT]}; {identity}connected package={package or 'unknown'}; "
        f"foreground package={observed or 'unknown'}; {lock_description}; "
        f"lifecycle={(lifecycle_message or 'not reported by the app')[:_OBSERVATION_ERROR_LIMIT]}; "
        f"phase={failed_phase}; capture attempts={capture_attempts}; elapsed={max(0.0, elapsed_seconds):.2f}s"
        f"{'; ' + '; '.join(observations.errors) if observations.errors else ''}{remedy}"
    )


def _observations(
    session: AndroidShotRecoveryHost,
    package: str | None,
    foreground: str | None,
    lock_state: DeviceLockState | None,
    errors: list[str],
) -> RecoveryObservations:
    """Build the typed recovery snapshot with the selected device identity."""
    serial = session.emulator.serial if session.emulator is not None else None
    return RecoveryObservations(package, foreground, lock_state, serial, tuple(errors))
