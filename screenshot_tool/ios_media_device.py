"""Simulator rules shared by store stills and videos.

A batch replaces the app and its data, so only simulators whose name carries the
profile's ``dedicated_simulator_prefix`` are used. Appearance and status bar are set for
the media and restored afterwards; a simulator is shut down only if the batch booted it.
"""

from __future__ import annotations

from collections.abc import Callable

from .app_logger import AppLogger
from .ios_media_profile import MediaDevice, MediaProfile
from .ios_simulator import SimulatorDevice, SimulatorError, SimulatorInventory
from .ios_simulator_device import SimulatorDeviceControl
from .live_types import LiveError


def dedicated_device(
    profile: MediaProfile, inventory: SimulatorInventory, device: MediaDevice
) -> SimulatorDevice:
    """Resolve the slot's simulator, refusing one that is not dedicated to media."""
    resolved = inventory.resolve(device.simulator)
    prefix = profile.dedicated_simulator_prefix
    if not resolved.name.startswith(prefix):
        raise LiveError(
            f"simulator '{resolved.name}' is not dedicated to media (its name must start "
            f"with '{prefix}'); installing would delete that simulator's app data"
        )
    return resolved


def prepare_display(control: SimulatorDeviceControl, profile: MediaProfile) -> str:
    """Set appearance and status bar; return the appearance to restore.

    If a step fails, the appearance is put back before the error is raised (the caller
    has no previous value to restore yet).
    """
    previous = control.appearance()
    try:
        control.set_appearance(profile.appearance)
        control.override_status_bar(profile.status_bar_time)
    except SimulatorError:
        restore_simulator(control, previous, booted_here=False)
        raise
    return previous


def restore_simulator(control: SimulatorDeviceControl, appearance: str, booted_here: bool) -> None:
    """Undo the media changes; each step is attempted even if one fails."""
    # simctl cannot read overrides back, so the status bar is cleared, not restored; the
    # simulator is dedicated to media, so no one else's overrides are lost.
    steps: list[tuple[str, Callable[[], None]]] = [("status bar", control.clear_status_bar)]
    if appearance in ("light", "dark"):
        steps.append(("appearance", lambda: control.set_appearance(appearance)))
    if booted_here:
        steps.append(("shutdown", control.shutdown))
    for name, step in steps:
        try:
            step()
        except SimulatorError as error:
            AppLogger.warning(f"could not restore simulator {name}: {error}")
