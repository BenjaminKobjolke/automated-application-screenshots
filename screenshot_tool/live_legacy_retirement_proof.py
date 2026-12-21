"""Read-only absence observations for the specifically authorized legacy attempt."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from screenshot_tool.live_recovery_device_identity import (
    avd_processes,
    port_is_available,
    refuse_same_avd_processes,
)
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity


@dataclass(frozen=True)
class AbsenceInventory:
    """Complete source observations required before stale metadata can be trusted."""

    attempt_ended: bool
    bridge: ProcessIdentity | None
    endpoint: tuple[str, int] | None  # None only once the metadata naming it is already retired
    associated_processes: tuple[ProcessIdentity, ...]
    avd_processes: tuple[ProcessIdentity, ...]
    adb_devices: Mapping[str, str]
    avd_for_serial: Mapping[str, str]
    inventory_complete: bool


@dataclass(frozen=True)
class LegacyAbsenceProbe:
    """Injectable, read-only host probes; tests use synthetic inventory only."""

    scan_avd: Callable[[str], Sequence[ProcessIdentity]] = avd_processes
    endpoint_available: Callable[[str, int], bool] | None = None

    def prove_absent(self, avd: str, inventory: AbsenceInventory) -> None:
        """Raise when any resource is active or the inventory cannot prove absence."""
        _validate_inventory(inventory)
        _validate_processes(self, avd, inventory)
        if inventory.endpoint is not None:
            _validate_endpoint(self, inventory.endpoint)


def _validate_inventory(inventory: AbsenceInventory) -> None:
    if not inventory.attempt_ended:
        raise LiveError("legacy attempt may still be active")
    if not inventory.inventory_complete:
        raise LiveError("legacy resource inventory is incomplete")
    if inventory.bridge is not None:
        from screenshot_tool.process_tree import ProcessObservationKind, observe_process

        if observe_process(inventory.bridge).kind is not ProcessObservationKind.ABSENT:
            raise LiveError("legacy bridge absence is unconfirmed")
    if inventory.adb_devices:
        raise LiveError("ADB inventory contains an active or offline device")


def _validate_processes(probe: LegacyAbsenceProbe, avd: str, inventory: AbsenceInventory) -> None:
    from screenshot_tool.process_tree import ProcessObservationKind, observe_process

    for identity in inventory.associated_processes:
        if observe_process(identity).kind is not ProcessObservationKind.ABSENT:
            raise LiveError("legacy associated process remains or is ambiguous")
    observed_avd_processes = tuple(probe.scan_avd(avd))
    if inventory.avd_processes or observed_avd_processes:
        refuse_same_avd_processes(
            avd, lambda _avd: (*inventory.avd_processes, *observed_avd_processes)
        )
        raise LiveError("same-AVD process remains")


def _validate_endpoint(probe: LegacyAbsenceProbe, endpoint: tuple[str, int]) -> None:
    if endpoint[1] < 1 or endpoint[1] > 65535:
        raise LiveError("legacy endpoint is invalid")
    if endpoint[0] not in {"127.0.0.1", "localhost", "::1"}:
        raise LiveError("legacy endpoint host is not local")
    endpoint_probe = probe.endpoint_available or _port_available
    if not endpoint_probe(*endpoint):
        raise LiveError("legacy endpoint remains in use")


def _port_available(host: str, port: int) -> bool:
    """Use a loopback bind observation for local endpoints only."""
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise LiveError("legacy endpoint host is not local")
    return port_is_available(port)
