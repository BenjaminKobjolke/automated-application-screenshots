"""Session and request-file setup shared by the stop-owned dispatch tests."""

from __future__ import annotations

import json
from pathlib import Path

from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import ReservationState, ReservationStore


def error_session(folder: Path, store: ReservationStore) -> None:
    """Reserve the AVD for owner-a, write its owner record and mark it ERROR."""
    assert store.acquire("Pixel_9_Isolated", "owner-a", "generation-a", folder)
    assert OwnedSession("owner-a", "generation-a", "Pixel_9_Isolated", folder).create_owner_record()
    assert store.update("Pixel_9_Isolated", "generation-a", state=ReservationState.ERROR)


def request_file(path: Path, *, all_null: bool = False) -> Path:
    """Write a complete restoration request, optionally with every obligation null."""
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "avd": "Pixel_9_Isolated",
                "restoration": {
                    "uninstall_package": None if all_null else "com.example.app",
                    "rotation": None if all_null else {
                        "accelerometer_rotation": "1",
                        "user_rotation": "0",
                    },
                    "network_enabled": None if all_null else True,
                },
            }
        ),
        encoding="utf-8",
    )
    return path
