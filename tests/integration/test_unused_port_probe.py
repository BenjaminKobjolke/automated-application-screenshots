"""Drive the real legacy endpoint probe against checked local ports."""

import socket

import pytest
from unused_ports import checked_unused_port_pair

from screenshot_tool.live_legacy_retirement_proof import AbsenceInventory, LegacyAbsenceProbe
from screenshot_tool.live_types import LiveError


def test_legacy_endpoint_requires_both_ports_to_stay_free() -> None:
    host = "127.0.0.1"
    port = checked_unused_port_pair()
    avd = "Synthetic_AVD"
    inventory = AbsenceInventory(
        attempt_ended=True,
        bridge=None,
        endpoint=(host, port),
        associated_processes=(),
        avd_processes=(),
        adb_devices={},
        avd_for_serial={},
        inventory_complete=True,
    )
    probe = LegacyAbsenceProbe(scan_avd=lambda _avd: ())

    probe.prove_absent(avd, inventory)
    for member in (port, port + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
            blocker.bind((host, member))
            with pytest.raises(LiveError, match="legacy endpoint remains in use"):
                probe.prove_absent(avd, inventory)
    probe.prove_absent(avd, inventory)
