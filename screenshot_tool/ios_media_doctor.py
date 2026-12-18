"""Read-only checks that a Mac can run a store-media profile.

Nothing here boots, installs, erases or changes a simulator or Xcode selection.
"""

from __future__ import annotations

import plistlib
import shutil
import socket
import sys
from collections.abc import Callable
from dataclasses import dataclass

from .ios_media_profile import MediaProfile
from .ios_media_slots import SLOT_SIZES
from .ios_simulator import SimulatorError, SimulatorInventory


@dataclass(frozen=True)
class DoctorCheck:
    """One check and its outcome."""

    name: str
    ok: bool
    detail: str


def run_doctor(
    profile: MediaProfile,
    inventory: SimulatorInventory,
    which: Callable[[str], str | None] = shutil.which,
    platform: str = sys.platform,
) -> list[DoctorCheck]:
    """Return every check; the profile is runnable when all are ``ok``."""
    checks = [
        DoctorCheck("macOS", platform == "darwin", f"platform {platform}"),
        _tool("xcrun", which, required=True),
        _tool("ffprobe", which, required=False),
        _app_bundle(profile),
        _port(profile.port),
    ]
    checks.extend(_simulators(profile, inventory))
    return checks


def _tool(name: str, which: Callable[[str], str | None], required: bool) -> DoctorCheck:
    found = which(name) is not None
    detail = "found" if found else ("missing" if required else "missing (needed for video only)")
    return DoctorCheck(name, found or not required, detail)


def _app_bundle(profile: MediaProfile) -> DoctorCheck:
    info = profile.app_bundle / "Info.plist"
    if not info.is_file():
        return DoctorCheck(
            "app bundle", False, f"{profile.app_bundle.name} not built (no Info.plist)"
        )
    try:
        with info.open("rb") as handle:
            plist = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException) as error:
        return DoctorCheck("app bundle", False, f"Info.plist unreadable: {error}")
    bundle_id = plist.get("CFBundleIdentifier")
    platforms = plist.get("CFBundleSupportedPlatforms", [])
    if bundle_id != profile.bundle_id:
        return DoctorCheck("app bundle", False, f"bundle id {bundle_id} != {profile.bundle_id}")
    if "iPhoneSimulator" not in platforms:
        return DoctorCheck("app bundle", False, f"not a simulator build (platforms {platforms})")
    version = f"{plist.get('CFBundleShortVersionString')} ({plist.get('CFBundleVersion')})"
    return DoctorCheck("app bundle", True, f"{bundle_id} {version}, simulator build")


def _port(port: int) -> DoctorCheck:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", port))
    except OSError as error:
        return DoctorCheck("port", False, f"127.0.0.1:{port} is in use ({error.strerror})")
    finally:
        probe.close()
    return DoctorCheck("port", True, f"127.0.0.1:{port} is free")


def _simulators(profile: MediaProfile, inventory: SimulatorInventory) -> list[DoctorCheck]:
    checks = []
    for device in profile.devices:
        name = f"simulator {device.slot}"
        try:
            found = inventory.resolve(device.simulator)
        except SimulatorError as error:
            checks.append(DoctorCheck(name, False, str(error)))
            continue
        sizes = ", ".join(f"{w}x{h}" for w, h in SLOT_SIZES[device.slot])
        detail = (
            f"{found.name} ({found.device_type or 'unknown type'}, iOS {found.runtime_version}, "
            f"{found.state}); slot accepts {sizes}"
        )
        checks.append(DoctorCheck(name, True, detail))
    return checks
