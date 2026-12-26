"""Requests, identity evidence and replies for an external Android attach."""

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import Enum

from .live_types import LiveError

EXTERNAL_ATTACH_COMMAND = "reattach_external"
MAX_ATTACH_TIMEOUT = 60.0
_PACKAGE_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+")


@dataclass(frozen=True)
class ExternalAttachRequest:
    """The app process the caller observed after an external launch."""

    package: str
    pid: int
    timeout: float = MAX_ATTACH_TIMEOUT

    def __post_init__(self) -> None:
        validate_android_package(self.package)
        if not isinstance(self.pid, int) or isinstance(self.pid, bool) or self.pid <= 0:
            raise ValueError("pid must be a positive integer")
        if (
            not isinstance(self.timeout, (int, float))
            or isinstance(self.timeout, bool)
            or not 0 < self.timeout <= MAX_ATTACH_TIMEOUT
        ):
            raise ValueError(f"timeout must be a number above 0 and at most {MAX_ATTACH_TIMEOUT:g}")


def validate_android_package(package: object) -> str:
    """Return a package ID safe to pass to the Android shell."""
    if not isinstance(package, str) or not _PACKAGE_ID.fullmatch(package):
        raise ValueError("package must be a valid Android application id")
    return package


def parse_external_attach_request(data: Mapping[str, object]) -> ExternalAttachRequest:
    """Validate the caller's package, PID and optional timeout."""
    package = data.get("package")
    pid = data.get("pid")
    timeout = data.get("timeout", MAX_ATTACH_TIMEOUT)
    if not isinstance(package, str):
        raise ValueError("package must be a valid Android application id")
    if not isinstance(pid, int):
        raise ValueError("pid must be a positive integer")
    if not isinstance(timeout, (int, float)):
        raise ValueError("timeout must be a number")
    return ExternalAttachRequest(package, pid, timeout)


class ExternalAttachReason(str, Enum):
    """Machine-readable refusals returned by the attach workflow."""

    FLUTTER_STILL_RUNNING = "flutter_still_running"
    DEVICE_MISMATCH = "device_mismatch"
    PROCESS_MISMATCH = "process_mismatch"
    NO_MATCHING_APP = "no_matching_app"
    APP_NOT_RESPONDING = "app_not_responding"
    PROCESS_CHANGED = "process_changed"
    DEVICE_UNREADABLE = "device_unreadable"


class ExternalAttachRefused(LiveError):
    """Attach failed without requesting a reset or relaunch."""

    def __init__(self, reason: ExternalAttachReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class AppProcessIdentity:
    """Android package, PID, real UID and process start time in clock ticks."""

    package: str
    pid: int
    uid: int
    start_ticks: int


@dataclass(frozen=True)
class ExternalAttachment:
    """A verified external app connection on the selected emulator."""

    serial: str
    avd: str
    app: AppProcessIdentity
    generation: str | None = None

    def to_json(self) -> dict[str, object]:
        """Build the public success reply."""
        reply = {
            "ok": True,
            "command": EXTERNAL_ATTACH_COMMAND,
            "result": "attached",
            "relaunched": False,
            "reset": False,
            "device": {"serial": self.serial, "avd": self.avd},
            "app": asdict(self.app),
        }
        if self.generation is not None:
            reply["generation"] = self.generation
        return reply
