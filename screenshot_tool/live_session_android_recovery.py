"""Restore the connected Android app before capturing a named screen."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from .android_emulator import AndroidEmulator
from .live_app_link import LiveAppLink
from .live_system_window import SystemWindow
from .live_types import LiveError, ShotRequest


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
    """Restore the tracked package when needed, then capture its named screen."""
    recovered = _restore_tracked_app(session)
    try:
        return capture(session.app_link, request, command_timeout)
    except LiveError as error:
        if not _is_inactive_lifecycle_error(error.message):
            raise
        if recovered:
            raise _recovery_error(
                session, error.message, "the app remained inactive after its foreground restore"
            ) from error

        _restore_tracked_app(session, error.message)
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
) -> bool:
    """Launch the recorded package once and verify Android resumed it."""
    window = session._system_window
    package = window.app_package if window is not None else None
    if window is None or package is None:
        if lifecycle_message is None:
            return False
        raise _recovery_error(session, lifecycle_message, "the connected app package was not recorded")

    foreground: str | None = None
    try:
        try:
            foreground = window.foreground_package()
        except Exception:
            foreground = None
        if lifecycle_message is None and foreground == package:
            return False
        window.launch_app()
        foreground = window.foreground_package()
    except Exception as error:
        raise _recovery_error(
            session, lifecycle_message, str(error), package, foreground
        ) from error

    if foreground != package:
        raise _recovery_error(
            session,
            lifecycle_message,
            "Android did not resume the connected app",
            package,
            foreground,
        )
    return True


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
) -> LiveError:
    """Include the tracked package, current foreground, and lifecycle in failures."""
    observed = foreground
    if observed is None:
        try:
            if session._system_window is not None:
                observed = session._system_window.foreground_package()
            elif session.emulator is not None:
                observed = session.emulator.device_screen().foreground_package()
        except Exception as error:
            observed = f"unavailable ({error})"
    return LiveError(
        "Android named shot recovery failed: "
        f"{reason}; connected package={package or 'unknown'}; "
        f"foreground package={observed or 'unknown'}; "
        f"lifecycle={lifecycle_message or 'not reported by the app'}"
    )
