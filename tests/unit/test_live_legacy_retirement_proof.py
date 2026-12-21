"""Synthetic, mutation-free tests for legacy absence observations."""

from dataclasses import replace

import pytest

from screenshot_tool import live_legacy_retirement_proof as proof
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity


@pytest.fixture
def inventory():
    return proof.AbsenceInventory(
        attempt_ended=True, bridge=None, endpoint=("127.0.0.1", 49152),
        associated_processes=(), avd_processes=(), adb_devices={},
        avd_for_serial={}, inventory_complete=True,
    )


def test_accepts_complete_empty_synthetic_inventory(inventory):
    probe = proof.LegacyAbsenceProbe(
        scan_avd=lambda _avd: (), endpoint_available=lambda _host, _port: True
    )
    probe.prove_absent("Synthetic_AVD", inventory)


@pytest.mark.parametrize("field,value", [
    ("attempt_ended", False), ("inventory_complete", False),
    ("adb_devices", {"emulator-5554": "offline"}),
    ("avd_processes", (ProcessIdentity(99999999, 1.0, "Synthetic_AVD"),)),
])
def test_refuses_ambiguous_inventory_without_mutation(inventory, field, value):
    probe = proof.LegacyAbsenceProbe(
        scan_avd=lambda _avd: (), endpoint_available=lambda _host, _port: True
    )
    with pytest.raises(LiveError):
        probe.prove_absent("Synthetic_AVD", replace(inventory, **{field: value}))


def test_refuses_endpoint_still_bound(inventory):
    probe = proof.LegacyAbsenceProbe(
        scan_avd=lambda _avd: (), endpoint_available=lambda _host, _port: False
    )
    with pytest.raises(LiveError, match="endpoint remains in use"):
        probe.prove_absent("Synthetic_AVD", inventory)


def test_refuses_active_process_in_complete_inventory(inventory, monkeypatch):
    from screenshot_tool import process_tree

    identity = ProcessIdentity(12345, 10.0, "synthetic")
    monkeypatch.setattr(
        process_tree, "observe_process",
        lambda _identity: process_tree.ProcessObservation(process_tree.ProcessObservationKind.MATCHING),
    )
    probe = proof.LegacyAbsenceProbe(
        scan_avd=lambda _avd: (), endpoint_available=lambda _host, _port: True
    )
    with pytest.raises(LiveError, match="process remains or is ambiguous"):
        probe.prove_absent(
            "Synthetic_AVD", replace(inventory, associated_processes=(identity,))
        )


def test_refuses_same_avd_process_from_current_scan(inventory, monkeypatch):
    from screenshot_tool import live_recovery_device_identity
    from screenshot_tool.process_tree import ProcessObservation, ProcessObservationKind

    monkeypatch.setattr(
        live_recovery_device_identity, "observe_process",
        lambda _identity: ProcessObservation(ProcessObservationKind.MATCHING),
    )
    probe = proof.LegacyAbsenceProbe(
        scan_avd=lambda _avd: (ProcessIdentity(12345, 10.0, "Synthetic_AVD"),),
        endpoint_available=lambda _host, _port: True,
    )
    with pytest.raises(LiveError, match="unowned emulator"):
        probe.prove_absent("Synthetic_AVD", inventory)


def test_refuses_non_loopback_endpoint(inventory):
    probe = proof.LegacyAbsenceProbe(
        scan_avd=lambda _avd: (), endpoint_available=lambda _host, _port: True
    )
    with pytest.raises(LiveError, match="endpoint host is not local"):
        probe.prove_absent("Synthetic_AVD", replace(inventory, endpoint=("example.com", 80)))
