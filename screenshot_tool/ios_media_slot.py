"""Exclusive, prepared use of one slot's dedicated simulator (shared by stills and video).

Order matters: the simulator is resolved and checked (name, model, runtime, run UDID),
then locked, then booted and prepared. Whatever happens inside, the display is restored,
a simulator booted here is shut down again and the lock is released.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date

from .ios_media_device import MediaDisplay
from .ios_media_environment import device_facts
from .ios_media_ownership import SimulatorLock, dedicated_device, lock_directory
from .ios_media_profile import MediaDevice, MediaProfile
from .ios_simulator import SimulatorInventory
from .ios_simulator_device import SimulatorDeviceControl

BOOT_TIMEOUT_S = 600.0


@dataclass(frozen=True)
class SlotSimulator:
    """A locked, booted and prepared simulator."""

    control: SimulatorDeviceControl
    display: MediaDisplay
    facts: dict[str, str]  # model, iOS version, runtime build (ios_media_environment)


@contextmanager
def media_simulator(
    profile: MediaProfile,
    inventory: SimulatorInventory,
    device: MediaDevice,
    purpose: str,
    expected_udid: str | None = None,
    today: Callable[[], date] = date.today,
) -> Iterator[SlotSimulator]:
    """Yield the slot's simulator, ready for media; undo everything afterwards."""
    resolved = dedicated_device(profile, inventory, device, expected_udid)
    with SimulatorLock(resolved.udid, purpose):
        facts = device_facts(resolved, inventory.run)
        control = SimulatorDeviceControl(resolved, inventory.run)
        state = lock_directory() / f"{resolved.udid}.display.json"
        display = MediaDisplay(control, profile, BOOT_TIMEOUT_S, today, state)
        booted_here = False
        try:
            # Inside the try: an interrupt right after booting still restores and shuts down.
            booted_here = control.boot(BOOT_TIMEOUT_S)
            display.prepare(booted_here)
            yield SlotSimulator(control, display, facts)
        finally:
            display.restore(booted_here)
