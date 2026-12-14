"""Request, device and restoration fakes shared by the owned recovery tests."""

from __future__ import annotations

from screenshot_tool.live_recovery_device import RecoveredDevice
from screenshot_tool.live_recovery_types import ObligationStatus, RecoveryRequest
from screenshot_tool.process_tree import ProcessIdentity


def owned_request(*, package: str | None = None) -> RecoveryRequest:
    """Build a Pixel_9_Demos request that restores at most one package."""
    return RecoveryRequest.model_validate(
        {
            "schema_version": 1,
            "avd": "Pixel_9_Demos",
            "restoration": {
                "uninstall_package": package,
                "rotation": None,
                "network_enabled": None,
            },
        }
    )


class FakeDevice:
    """Boot a fake emulator on demand and persist its identity."""

    def __init__(self, *, persist_resources, **_kwargs):
        self.persist_resources = persist_resources

    def open(self, *, boot_if_missing: bool = True) -> RecoveredDevice | None:
        if not boot_if_missing:
            return None
        identity = ProcessIdentity(321, 10.0, "Pixel_9_Demos")
        assert self.persist_resources(recovery_emulator=identity, recovery_serial="emulator-5554")
        return RecoveredDevice("emulator-5554", identity, True)


class FakeRestore:
    """Mark the uninstall obligation done and persist the progress."""

    def __init__(self, *, progress, persist_progress, **_kwargs):
        self.progress = progress
        self.persist_progress = persist_progress

    def execute(self):
        completed = self.progress.model_copy(
            update={"uninstall_package": ObligationStatus.DONE}
        )
        assert self.persist_progress(completed)
        return completed
