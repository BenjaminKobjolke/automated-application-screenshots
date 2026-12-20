"""Observe and restore the selected Android device before a named screenshot."""

from __future__ import annotations

import time

from .android_device_lock import DeviceLockState
from .device_screen import DeviceScreen
from .live_session_android_recovery_diagnostics import (
    AndroidShotRecoveryHost,
    RecoveryObservations,
    observations,
    recovery_error,
)
from .live_types import LiveError

RESTORE_POLL_SECONDS = 0.25


def restore_tracked_app(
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
            raise recovery_error(
                session,
                lifecycle_message,
                "Android device controls are unavailable",
                RecoveryObservations(package),
            )
        return None
    initial = _observe_for_restore(screen, package, lifecycle_message, deadline)
    if initial is None:
        return None
    return _wake_and_restore(session, screen, initial, lifecycle_message, deadline)


def _wake_and_restore(
    session: AndroidShotRecoveryHost,
    screen: DeviceScreen,
    initial: RecoveryObservations,
    lifecycle_message: str | None,
    deadline: float,
) -> RecoveryObservations:
    """Wake once and poll for the tracked package within the remaining budget."""
    package = initial.package
    foreground = initial.foreground
    observation_errors = list(initial.errors)
    try:
        screen.wake_and_dismiss(timeout=_remaining_restore_time(deadline))
        if package is not None:
            screen.launch_app(package, timeout=_remaining_restore_time(deadline))
        last_lock_state = initial.lock_state
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                last_lock_state = screen.device_lock_state(timeout=min(remaining, 5.0))
            except Exception as error:
                observation_errors.append(f"lock state: {error}")
            foreground = screen.foreground_package(timeout=_remaining_restore_time(deadline))
            if last_lock_state is not None and last_lock_state.locked is True:
                raise recovery_error(
                    session,
                    lifecycle_message,
                    "keyguard remains showing after wake and dismiss",
                    observations(session, package, foreground, last_lock_state, observation_errors),
                )
            if package is None or foreground == package:
                return observations(
                    session, package, foreground, last_lock_state, observation_errors
                )
            time.sleep(min(RESTORE_POLL_SECONDS, max(0, deadline - time.monotonic())))
        reason = (
            "lock state is unreadable after wake and dismiss; inspect Android power and policy output"
            if last_lock_state.locked is None
            else "Android did not resume the connected app"
        )
        raise recovery_error(
            session,
            lifecycle_message,
            reason,
            observations(session, package, foreground, last_lock_state, observation_errors),
        )
    except Exception as error:
        if isinstance(error, LiveError) and error.message.startswith(
            "Android named shot recovery failed:"
        ):
            raise
        observation_errors.append(str(error))
        raise recovery_error(
            session,
            lifecycle_message,
            str(error),
            observations(session, package, foreground, initial.lock_state, observation_errors),
        ) from error


def _observe_for_restore(
    screen: DeviceScreen,
    package: str | None,
    lifecycle_message: str | None,
    deadline: float,
) -> RecoveryObservations | None:
    """Skip inconclusive preflight checks unless the connector already reported inactivity."""
    foreground: str | None = None
    lock_state: DeviceLockState | None = None
    observation_errors: list[str] = []
    try:
        lock_state = screen.device_lock_state(timeout=min(_remaining_restore_time(deadline), 5.0))
    except Exception as error:
        if lifecycle_message is None:
            return None
        observation_errors.append(f"lock state: {error}")
    try:
        foreground = screen.foreground_package(timeout=_remaining_restore_time(deadline))
    except Exception as error:
        lock_not_confirmed = lock_state is not None and lock_state.locked is not True
        if lifecycle_message is None and lock_not_confirmed:
            return None
        observation_errors.append(f"foreground package: {error}")

    locked = lock_state is not None and lock_state.locked is True
    unfocused = package is not None and foreground != package
    if lifecycle_message is None and not (locked or unfocused):
        return None
    return RecoveryObservations(package, foreground, lock_state, errors=tuple(observation_errors))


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
