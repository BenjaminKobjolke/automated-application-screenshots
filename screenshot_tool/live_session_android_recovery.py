"""Restore the connected Android app before capturing a named screen."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from .android_device_lock import DeviceLockState
from .android_emulator import AndroidEmulator
from .device_screen import DeviceScreen
from .live_app_link import LiveAppLink
from .live_system_window import SystemWindow
from .live_types import LiveError, ShotRequest

_RESTORE_POLL_SECONDS = 0.25


class AndroidShotRecoveryHost(Protocol):
    """Live-session state needed to recover an Android named screenshot."""

    app_link: LiveAppLink
    emulator: AndroidEmulator | None
    _system_window: SystemWindow | None


def capture_named_android_shot(
    session: AndroidShotRecoveryHost,
    request: ShotRequest,
    command_timeout: float,
    capture: Callable[[LiveAppLink, ShotRequest, float], Path],
) -> Path:
    """Restore a locked or unfocused device once, then capture through the app connector."""
    recovered = _restore_tracked_app(session, timeout=command_timeout)
    try:
        return capture(session.app_link, request, command_timeout)
    except LiveError as error:
        if not _is_inactive_lifecycle_error(error.message):
            raise
        if not recovered:
            _restore_tracked_app(session, error.message, command_timeout)
        try:
            return capture(session.app_link, request, command_timeout)
        except LiveError as retry_error:
            if not _is_inactive_lifecycle_error(retry_error.message):
                raise
            raise _recovery_error(
                session,
                retry_error.message,
                "the app remained inactive after its foreground restore",
            ) from retry_error


def _restore_tracked_app(
    session: AndroidShotRecoveryHost,
    lifecycle_message: str | None = None,
    timeout: float = 30.0,
) -> bool:
    """Restore the selected device once when it is locked, unfocused, or app-inactive."""
    deadline = time.monotonic() + min(timeout, 30.0)
    window = session._system_window
    package = window.app_package if window is not None else None
    screen = _device_screen(session)
    if screen is None:
        if lifecycle_message is not None:
            raise _recovery_error(session, lifecycle_message, "Android device controls are unavailable")
        return False

    foreground: str | None = None
    lock_state: DeviceLockState | None = None
    try:
        lock_state = screen.device_lock_state(
            timeout=min(_remaining_restore_time(deadline), 5.0)
        )
    except Exception as error:
        if lifecycle_message is None:
            return False
        raise _recovery_error(
            session,
            lifecycle_message,
            f"could not observe Android recovery state: {error}",
            package,
        ) from error
    try:
        foreground = screen.foreground_package(timeout=_remaining_restore_time(deadline))
    except Exception as error:
        if lifecycle_message is None and lock_state.locked is not True:
            return False
        raise _recovery_error(
            session,
            lifecycle_message,
            f"could not read Android foreground package: {error}",
            package,
            lock_state=lock_state,
        ) from error

    needs_restore = (
        lifecycle_message is not None
        or lock_state.locked is True
        or (package is not None and foreground != package)
    )
    if not needs_restore:
        return False

    try:
        screen.wake_and_dismiss(timeout=_remaining_restore_time(deadline))
        if package is not None:
            screen.launch_app(package, timeout=_remaining_restore_time(deadline))
        last_lock_state = lock_state
        while (remaining := deadline - time.monotonic()) > 0:
            last_lock_state = screen.device_lock_state(timeout=min(remaining, 5.0))
            foreground = screen.foreground_package(timeout=_remaining_restore_time(deadline))
            if last_lock_state.locked is True:
                raise _recovery_error(
                    session,
                    lifecycle_message,
                    "keyguard remains showing after wake and dismiss",
                    package,
                    foreground,
                    last_lock_state,
                )
            if package is None or foreground == package:
                return True
            time.sleep(min(_RESTORE_POLL_SECONDS, max(0, deadline - time.monotonic())))
        reason = (
            "lock state is unreadable after wake and dismiss"
            if last_lock_state.locked is None
            else "Android did not resume the connected app"
        )
        raise _recovery_error(
            session, lifecycle_message, reason, package, foreground, last_lock_state
        )
    except LiveError as error:
        if error.message.startswith("Android named shot recovery failed:"):
            raise
        raise _recovery_error(
            session, lifecycle_message, str(error), package, foreground, lock_state
        ) from error
    except Exception as error:
        raise _recovery_error(
            session, lifecycle_message, str(error), package, foreground, lock_state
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
    package: str | None = None,
    foreground: str | None = None,
    lock_state: DeviceLockState | None = None,
) -> LiveError:
    """Include tracked identity, lock observation, foreground, lifecycle, and remedy."""
    window = session._system_window
    package = package or (window.app_package if window is not None else None)
    observed = foreground
    if observed is None:
        try:
            screen = _device_screen(session)
            if screen is not None:
                observed = screen.foreground_package()
        except Exception as error:
            observed = f"unavailable ({error})"
    if lock_state is None:
        try:
            screen = _device_screen(session)
            if screen is not None:
                lock_state = screen.device_lock_state()
        except Exception:
            pass
    if lock_state is None or lock_state.locked is None:
        lock_description = "lock state unreadable"
        if lock_state is not None and lock_state.error:
            lock_description += f" ({lock_state.error})"
    elif lock_state.locked:
        lock_description = "keyguard showing or device asleep"
    else:
        lock_description = "device awake and keyguard clear"
    remedy = "; unlock the emulator and retry" if lock_state is not None and lock_state.locked else ""
    return LiveError(
        "Android named shot recovery failed: "
        f"{reason}; connected package={package or 'unknown'}; "
        f"foreground package={observed or 'unknown'}; {lock_description}; "
        f"lifecycle={lifecycle_message or 'not reported by the app'}{remedy}"
    )
