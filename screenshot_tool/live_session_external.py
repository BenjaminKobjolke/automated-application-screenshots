"""Attach to an Android app launched outside the live session."""

import time
from typing import Protocol

from .android_app_process import AndroidAppProcess
from .android_emulator import AndroidEmulator
from .demo_server import DemoServer
from .emulator_claim import OwnedClaim
from .flutter_daemon import FlutterDaemon
from .live_app_link import LiveAppLink
from .live_config import LiveSettings, LiveTarget
from .live_external_types import (
    ExternalAttachment,
    ExternalAttachReason,
    ExternalAttachRefused,
    ExternalAttachRequest,
)
from .live_system_window import SystemWindow
from .live_types import LiveConnectionLost, LiveError

_DAEMON_POLL_SECONDS = 0.1
_MISMATCH = ExternalAttachReason.DEVICE_MISMATCH
_UNREADABLE = ExternalAttachReason.DEVICE_UNREADABLE
_NO_APP = ExternalAttachReason.NO_MATCHING_APP


class ExternalAppProcess:
    """Leave liveness detection to the socket after Flutter has exited."""

    @property
    def output(self) -> str:
        """Return empty output because this process has no Flutter daemon."""
        return ""

    def is_running(self) -> bool:
        """Let the app link wait for a response or report a lost connection."""
        return True


class ExternalAttachHost(Protocol):
    """Session state required for external attachment."""

    settings: LiveSettings
    daemon: FlutterDaemon
    emulator: AndroidEmulator | None
    server: DemoServer
    app_link: LiveAppLink
    _external: bool
    _system_window: SystemWindow | None


def attach_external_app(
    session: ExternalAttachHost,
    request: ExternalAttachRequest,
) -> ExternalAttachment:
    """Verify the device and process, then probe its existing connector."""
    deadline = time.monotonic() + request.timeout
    emulator = session.emulator
    if session.settings.target is not LiveTarget.ANDROID_EMULATOR or emulator is None:
        raise ExternalAttachRefused(_MISMATCH, "reattach_external requires an Android emulator")
    serial = emulator.serial
    if serial is None:
        raise ExternalAttachRefused(_MISMATCH, "the session has no selected Android serial")

    _wait_for_flutter_exit(session.daemon, deadline)
    session._external = True
    session.app_link.daemon = ExternalAppProcess()
    claim = emulator.claim if isinstance(emulator.claim, OwnedClaim) else None
    expected_avd = claim.avd if claim is not None else session.settings.avd
    try:
        probe = emulator.app_process()
        avd = _verify_device(probe, serial, expected_avd, claim, deadline)
        app = probe.identity(request.package, _time_left(deadline))
        if app is None or app.pid != request.pid:
            raise ExternalAttachRefused(
                ExternalAttachReason.PROCESS_MISMATCH,
                f"{request.package} is not running as exactly PID {request.pid}",
            )
        _find_connection(session, probe, app.uid, deadline)
        if probe.identity(request.package, _time_left(deadline)) != app:
            raise ExternalAttachRefused(
                ExternalAttachReason.PROCESS_CHANGED,
                f"{request.package} changed process identity during attachment",
            )
        _verify_device(probe, serial, avd, claim, deadline)
        _time_left(deadline)
        session._system_window = SystemWindow(emulator.device_screen(), request.package)
    except ExternalAttachRefused:
        raise
    except (LiveError, OSError) as error:
        raise ExternalAttachRefused(_UNREADABLE, str(error)) from error
    return ExternalAttachment(serial, avd, app, claim.generation if claim is not None else None)


def _wait_for_flutter_exit(daemon: FlutterDaemon, deadline: float) -> None:
    while daemon.is_running():
        remaining = _time_left(deadline, ExternalAttachReason.FLUTTER_STILL_RUNNING)
        time.sleep(min(_DAEMON_POLL_SECONDS, remaining))


def _verify_device(
    probe: AndroidAppProcess,
    serial: str,
    expected_avd: str | None,
    claim: OwnedClaim | None,
    deadline: float,
) -> str:
    avd = probe.avd_name(_time_left(deadline))
    if expected_avd is not None and avd != expected_avd:
        raise ExternalAttachRefused(
            _MISMATCH,
            f"{serial} runs AVD {avd!r}, expected {expected_avd!r}",
        )
    if claim is not None:
        try:
            valid = claim.validate_serial(serial, avd)
        except LiveError as error:
            raise ExternalAttachRefused(_MISMATCH, str(error)) from error
        if not valid:
            raise ExternalAttachRefused(_MISMATCH, f"{serial} does not match the owned generation")
    return avd


def _find_connection(
    session: ExternalAttachHost,
    probe: AndroidAppProcess,
    uid: int,
    deadline: float,
) -> None:
    while True:
        remaining = _time_left(deadline, _NO_APP)
        responded = _probe_connection(session.app_link, remaining)
        if responded and probe.has_connection(uid, session.settings.port, _time_left(deadline)):
            return
        remaining = _time_left(deadline, _NO_APP)
        try:
            accepted = session.server.accept(remaining, keep_on_timeout=responded)
        except OSError as error:
            raise ExternalAttachRefused(
                _NO_APP, f"could not accept app connection: {error}"
            ) from error
        if not accepted:
            raise ExternalAttachRefused(_NO_APP, "no matching app connected before the deadline")


def _probe_connection(link: LiveAppLink, timeout: float) -> bool:
    try:
        link.request({"command": "list_screens"}, "screens", timeout)
    except LiveError as error:
        # A timed-out send can still target the expected app. Keep that socket.
        if isinstance(error, LiveConnectionLost) and not isinstance(error.__cause__, TimeoutError):
            return False
        raise ExternalAttachRefused(
            ExternalAttachReason.APP_NOT_RESPONDING,
            f"app did not answer list_screens: {error}",
        ) from error
    return True


def _time_left(
    deadline: float,
    reason: ExternalAttachReason = _UNREADABLE,
) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ExternalAttachRefused(reason, "external attach deadline expired")
    return remaining
