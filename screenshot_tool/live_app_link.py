"""Request and receive events on the app-side automation connection."""

import time
from typing import Protocol

from .app_logger import AppLogger
from .demo_protocol import DemoEvent
from .demo_server import DemoServer
from .live_config import LiveSettings
from .live_types import LiveConnectionLost, LiveError, LiveEventTimeout, LiveFlutterExited

_POLL_SECONDS = 0.1
# The connector's reset responds within about 65 seconds (60 seconds to prepare plus settling).
_RESET_REPLY_TIMEOUT = 90.0


def _now() -> str:
    """Return a short local time for the plain-text live session log."""
    return time.strftime("%H:%M:%S")


class AppProcess(Protocol):
    """The process that hosts the connected app (a Flutter daemon or a launched app)."""

    @property
    def output(self) -> str: ...

    def is_running(self) -> bool: ...


class LiveAppLink:
    """Coordinate app commands and events with the process that owns the app."""

    def __init__(self, server: DemoServer, daemon: AppProcess) -> None:
        self.server = server
        self.daemon = daemon

    def accept_and_reset(self, settings: LiveSettings, timeout: float) -> None:
        """Accept the app connection and apply its configured settings."""
        deadline = time.monotonic() + timeout
        last_error: LiveError | None = None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self.server.accept(remaining):
                if last_error is None:
                    raise LiveError(
                        "Flutter app did not connect before timeout", self.daemon.output
                    )
                if isinstance(last_error, LiveEventTimeout):
                    raise LiveError(
                        f"{last_error.message}; no other app completed the reset before timeout",
                        self.daemon.output,
                    ) from last_error
                raise LiveError(
                    "app connection lost before 'reset_done', "
                    f"no new connection before timeout: {last_error}",
                    self.daemon.output,
                ) from last_error
            accepted = _now()
            AppLogger.info(f"App connection accepted at {accepted}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LiveError("Flutter app did not connect before timeout", self.daemon.output)
            try:
                self.server.send({"command": "reset", "settings": settings.app_settings})
                sent = _now()
                AppLogger.info(f"Sent 'reset' at {sent}")
                remaining = deadline - time.monotonic()
                self.await_event("reset_done", min(remaining, _RESET_REPLY_TIMEOUT))
                return
            except OSError as error:
                last_error = LiveConnectionLost(
                    f"app connection lost while sending 'reset': {error}", self.daemon.output
                )
            except LiveEventTimeout:
                last_error = LiveEventTimeout(
                    f"app connected but never answered reset (connection accepted at {accepted}, "
                    f"reset sent at {sent})",
                    self.daemon.output,
                )
            except LiveConnectionLost as error:
                last_error = error
            AppLogger.info(f"Ignoring stale app connection: {last_error}")

    def request(self, request: dict[str, object], expected: str, timeout: float) -> DemoEvent:
        """Send one app command and wait for its matching event."""
        deadline = time.monotonic() + timeout
        try:
            self.server.send(request, timeout=timeout)
        except OSError as error:
            command = request.get("command", "unknown")
            raise LiveConnectionLost(
                f"app connection lost while sending {command!r}: {error}", self.daemon.output
            ) from error
        return self.await_event(expected, deadline - time.monotonic())

    def await_event(self, expected: str, timeout: float) -> DemoEvent:
        """Wait for an event while detecting daemon exit and app errors."""
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            if not self.daemon.is_running():
                raise LiveFlutterExited(
                    "Flutter process exited while waiting for the app", self.daemon.output
                )
            try:
                event = self.server.next_event(min(_POLL_SECONDS, remaining))
            except (ConnectionError, OSError) as error:
                raise LiveConnectionLost(
                    f"app connection lost while waiting for {expected!r}: {error}",
                    self.daemon.output,
                ) from error
            if event is None:
                continue
            if event.event == "error":
                raise LiveError(event.message or "app command failed")
            if event.event == expected:
                return event
        raise LiveEventTimeout(f"timed out waiting for app event {expected!r}", self.daemon.output)
