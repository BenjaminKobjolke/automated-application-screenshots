"""Recovery request and binding builders shared by the recovery store and claim tests."""

from __future__ import annotations

from pathlib import Path

from screenshot_tool.live_ownership import LiveOwner
from screenshot_tool.live_recovery_store import RecoveryBinding
from screenshot_tool.live_recovery_types import RecoveryRequest


def recovery_request(*, package: str | None = "com.example.validation") -> RecoveryRequest:
    return RecoveryRequest.model_validate(
        {
            "schema_version": 1,
            "avd": "Pixel_9_Isolated",
            "restoration": {
                "uninstall_package": package,
                "rotation": None,
                "network_enabled": None,
            },
        }
    )


def recovery_binding(folder: Path, *, package: str | None = "com.example.validation") -> RecoveryBinding:
    return RecoveryBinding(
        owner=LiveOwner("owner-a"),
        expected_generation="generation-a",
        folder=folder,
        request=recovery_request(package=package),
    )
