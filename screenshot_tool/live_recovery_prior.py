"""Resolve a half-saved recovery record left by an interrupted recovery cold boot."""

from __future__ import annotations

from collections.abc import Callable, Sequence

import psutil

from screenshot_tool.live_recovery_device_identity import process_serial
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import (
    ProcessIdentity,
    ProcessObservationKind,
    observe_process,
)


def launched_survivors(
    launcher: ProcessIdentity,
    avd: str,
    scan: Callable[[str], Sequence[ProcessIdentity]],
) -> list[tuple[ProcessIdentity, psutil.Process]]:
    """Find same-AVD children provably launched by a recorded launcher."""
    matches: list[tuple[ProcessIdentity, psutil.Process]] = []
    for identity in scan(avd):
        observation = observe_process(identity)
        if observation.kind is ProcessObservationKind.UNREADABLE:
            raise LiveError("recovery process inventory is unreadable")
        if observation.kind is not ProcessObservationKind.MATCHING or observation.process is None:
            continue
        process = observation.process
        try:
            if process.ppid() != launcher.pid or identity.create_time < launcher.create_time:
                continue
            try:
                current_launcher = psutil.Process(launcher.pid)
                if current_launcher.create_time() != launcher.create_time and current_launcher.create_time() <= identity.create_time:
                    continue
            except psutil.NoSuchProcess:
                pass
            matches.append((identity, process))
        except psutil.NoSuchProcess:
            continue
        except (psutil.AccessDenied, psutil.ZombieProcess, OSError) as error:
            raise LiveError("recovery process inventory is unreadable") from error
    return matches


def resolve_prior_recovery(
    identity: ProcessIdentity | None,
    serial: str | None,
    avd: str,
    scan: Callable[[str], Sequence[ProcessIdentity]],
    persist: Callable[..., bool],
) -> tuple[ProcessIdentity | None, str | None]:
    """Resolve a half-saved launcher or adopt its one provable surviving child."""
    if identity is None:
        return identity, serial
    observation = observe_process(identity)
    if observation.kind is ProcessObservationKind.UNREADABLE:
        raise LiveError("owned recovery process identity is unreadable")
    if observation.kind is ProcessObservationKind.MATCHING:
        if serial is None and observation.process is not None:
            serial = _persist_live_serial(identity, observation.process, avd, persist)
        return identity, serial
    return _adopt_survivor(identity, serial, avd, scan, persist)


def _persist_live_serial(
    identity: ProcessIdentity,
    process: psutil.Process,
    avd: str,
    persist: Callable[..., bool],
) -> str:
    """Record the serial a still-running recovery launcher names, or fail closed."""
    serial = process_serial(process, avd)
    if serial is None:
        raise LiveError("owned recovery process identity is unreadable")
    if not persist(recovery_emulator=identity, recovery_serial=serial):
        raise LiveError("recovery process identity could not be persisted")
    return serial


def _adopt_survivor(
    launcher: ProcessIdentity,
    serial: str | None,
    avd: str,
    scan: Callable[[str], Sequence[ProcessIdentity]],
    persist: Callable[..., bool],
) -> tuple[ProcessIdentity | None, str | None]:
    """Adopt the one child that outlived an absent launcher, or forget the launcher."""
    survivors = launched_survivors(launcher, avd, scan)
    if not survivors:
        return None, None
    if len(survivors) != 1:
        raise LiveError("owned recovery process identity is unreadable")
    child_identity, child = survivors[0]
    child_serial = process_serial(child, avd)
    if child_serial is None or (serial is not None and child_serial != serial):
        return None, None
    if not persist(recovery_emulator=child_identity, recovery_serial=child_serial):
        raise LiveError("recovery process identity could not be persisted")
    return child_identity, child_serial
