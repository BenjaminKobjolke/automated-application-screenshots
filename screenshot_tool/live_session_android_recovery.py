"""Restore the connected Android app before capturing a named screen."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from .live_app_link import LiveAppLink
from .live_session_android_recovery_diagnostics import (
    AndroidShotRecoveryHost,
    RecoveryObservations,
)
from .live_session_android_recovery_diagnostics import (
    recovery_error as _recovery_error,
)
from .live_session_android_restore import RESTORE_POLL_SECONDS
from .live_session_android_restore import restore_tracked_app as _restore_tracked_app
from .live_types import LiveError, ShotRequest


def capture_named_android_shot(
    session: AndroidShotRecoveryHost,
    request: ShotRequest,
    command_timeout: float,
    capture: Callable[[LiveAppLink, ShotRequest, float, set[str]], Path],
) -> Path:
    """Restore a locked or unfocused device once, then capture through the app connector."""
    started = time.monotonic()
    caller_deadline = started + command_timeout
    restore_started = time.monotonic()
    recovery_observations = _restore_tracked_app(
        session, timeout=min(30.0, max(0.0, caller_deadline - restore_started))
    )
    deadline = caller_deadline
    if recovery_observations is not None:
        deadline = min(caller_deadline, restore_started + 30.0)
    completed: set[str] = set()
    _require_recovery_time(session, deadline, None, recovery_observations)
    attempts = 1
    try:
        return capture(session.app_link, request, deadline - time.monotonic(), completed)
    except LiveError as error:
        if not _is_inactive_lifecycle_error(error.message):
            raise
        if recovery_observations is None:
            deadline = min(caller_deadline, time.monotonic() + 30.0)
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
            time.sleep(min(RESTORE_POLL_SECONDS, remaining))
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


def _is_inactive_lifecycle_error(message: str) -> bool:
    """Identify app lifecycle errors that a foreground restore can fix."""
    normalized = message.casefold()
    return "background" in normalized or (
        "lifecycle" in normalized and any(state in normalized for state in ("inactive", "paused"))
    )
