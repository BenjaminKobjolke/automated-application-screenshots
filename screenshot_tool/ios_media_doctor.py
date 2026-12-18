"""Read-only checks that a Mac can run a store-media profile.

Nothing here boots, installs, erases or changes a simulator or Xcode selection. A batch
replaces the app and its data on its simulators, so only dedicated ones pass.
"""

from __future__ import annotations

import shutil
import socket
import sys
from collections.abc import Callable
from dataclasses import dataclass

from .ios_app_bundle import AppBundleError, read_app_bundle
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
    try:
        info = read_app_bundle(profile.app_bundle)
    except AppBundleError as error:
        return DoctorCheck("app bundle", False, f"not built or unreadable: {error}")
    if info.bundle_id != profile.bundle_id:
        return DoctorCheck(
            "app bundle", False, f"bundle id {info.bundle_id} != {profile.bundle_id}"
        )
    if not info.is_simulator_build:
        return DoctorCheck(
            "app bundle", False, f"not a simulator build (platforms {list(info.platforms)})"
        )
    return DoctorCheck("app bundle", True, f"{info.bundle_id} {info.identity}, simulator build")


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
        if not found.name.startswith(profile.dedicated_simulator_prefix):
            detail = (
                f"{found.name} is not dedicated to media (name must start with "
                f"'{profile.dedicated_simulator_prefix}'); a batch would delete its app data"
            )
            checks.append(DoctorCheck(name, False, detail))
            continue
        sizes = ", ".join(f"{w}x{h}" for w, h in SLOT_SIZES[device.slot])
        detail = (
            f"{found.name} ({found.device_type or 'unknown type'}, iOS {found.runtime_version}, "
            f"{found.state}); slot accepts {sizes}"
        )
        checks.append(DoctorCheck(name, True, detail))
    return checks
