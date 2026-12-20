"""Typed observations and error formatting for Android shot recovery."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .android_device_lock import DeviceLockState
from .android_emulator import AndroidEmulator
from .live_app_link import LiveAppLink
from .live_system_window import SystemWindow
from .live_types import LiveError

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


def recovery_error(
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


def observations(
    session: AndroidShotRecoveryHost,
    package: str | None,
    foreground: str | None,
    lock_state: DeviceLockState | None,
    errors: list[str],
) -> RecoveryObservations:
    """Build the typed recovery snapshot with the selected device identity."""
    serial = session.emulator.serial if session.emulator is not None else None
    return RecoveryObservations(package, foreground, lock_state, serial, tuple(errors))
