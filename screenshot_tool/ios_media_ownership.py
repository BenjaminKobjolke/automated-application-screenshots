"""Which simulator a media batch may wipe, and proof that no one else is using it.

A batch uninstalls the app (and its data) and changes the simulator's language, so
before anything destructive the target must be exactly the expected simulator:

* its name starts with the profile's dedicated prefix (Xcode's defaults never do);
* its model and iOS version match the profile (when the profile names them);
* within a run it is the same UDID as before;
* the app bundle carries the profile's bundle id (only that app is uninstalled);
* this process holds the simulator's exclusive lock.

The lock is a kernel lock on a file per UDID. The kernel releases it when the
process ends, however it ends, so a leftover lock file never blocks a later run.
"""

from __future__ import annotations

import errno
import os
import sys
from pathlib import Path
from types import TracebackType

from .ios_app_bundle import AppBundleError, read_app_bundle
from .ios_media_profile import MediaDevice, MediaProfile
from .ios_simulator import SimulatorDevice, SimulatorInventory
from .live_types import LiveError

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

LOCK_DIR_ENV = "SCREENSHOT_TOOL_SIMULATOR_LOCKS"


def lock_directory() -> Path:
    """Where simulator locks live (overridable for tests)."""
    configured = os.environ.get(LOCK_DIR_ENV)
    if configured:
        return Path(configured)
    return Path.home() / ".cache" / "screenshot-tool" / "simulator-locks"


class SimulatorLock:
    """Exclusive use of one simulator by this process, released on exit or death."""

    def __init__(self, udid: str, purpose: str, directory: Path | None = None) -> None:
        self._path = (directory or lock_directory()) / f"{udid}.lock"
        self._purpose = purpose
        self._handle: int | None = None

    def acquire(self) -> None:
        """Take the lock or raise ``LiveError`` naming the current holder."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if sys.platform == "win32":
                # Leave the holder description readable by competing processes.
                os.lseek(handle, 4096, os.SEEK_SET)
                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
                os.lseek(handle, 0, os.SEEK_SET)
            else:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EAGAIN, errno.EACCES):
                os.close(handle)
                raise
            holder = _read_holder(handle)
            os.close(handle)
            raise LiveError(
                f"simulator {self._path.stem} is in use by another media run ({holder}); "
                "wait for it or stop it"
            ) from None
        try:
            os.ftruncate(handle, 0)
            os.write(handle, f"pid {os.getpid()}: {self._purpose}\n".encode())
        except OSError:
            os.close(handle)
            raise
        self._handle = handle

    def release(self) -> None:
        """Give the lock back (idempotent)."""
        handle, self._handle = self._handle, None
        if handle is not None:
            # Closing the descriptor releases the kernel lock on both platforms.
            os.close(handle)

    def __enter__(self) -> SimulatorLock:
        self.acquire()
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.release()


def dedicated_device(
    profile: MediaProfile,
    inventory: SimulatorInventory,
    device: MediaDevice,
    expected_udid: str | None = None,
) -> SimulatorDevice:
    """Resolve the slot's simulator and refuse anything but the intended media simulator."""
    resolved = inventory.resolve(device.simulator)
    prefix = profile.dedicated_simulator_prefix
    if not resolved.name.startswith(prefix):
        raise LiveError(
            f"simulator '{resolved.name}' is not dedicated to media (its name must start "
            f"with '{prefix}'); installing would delete that simulator's app data"
        )
    if device.device_type and not _same_type(resolved.device_type, device.device_type):
        raise LiveError(
            f"simulator '{resolved.name}' is a {resolved.device_type.rsplit('.', 1)[-1]}, "
            f"not the profile's {device.device_type}"
        )
    if device.runtime and resolved.runtime_version != device.runtime:
        raise LiveError(
            f"simulator '{resolved.name}' runs iOS {resolved.runtime_version}, "
            f"not the profile's {device.runtime}"
        )
    if expected_udid is not None and resolved.udid != expected_udid:
        raise LiveError(f"this run used another simulator for {device.slot}; start a new run")
    return resolved


def check_bundle_id(profile: MediaProfile) -> None:
    """Refuse an app bundle whose id differs from the profile's (it would uninstall another app)."""
    try:
        info = read_app_bundle(profile.app_bundle)
    except AppBundleError as error:
        raise LiveError(f"app bundle: {error}; build the app first") from error
    if info.bundle_id != profile.bundle_id:
        raise LiveError(
            f"the app bundle is {info.bundle_id}, but the profile manages {profile.bundle_id}"
        )


def _same_type(actual: str, expected: str) -> bool:
    return actual == expected or actual.rsplit(".", 1)[-1] == expected


def _read_holder(handle: int) -> str:
    try:
        os.lseek(handle, 0, os.SEEK_SET)
        return os.read(handle, 200).decode("utf-8", "replace").strip() or "unknown holder"
    except OSError:
        return "unknown holder"
