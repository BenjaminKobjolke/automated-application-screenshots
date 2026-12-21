"""Shared request and attempt helpers for owned-start acquisition store tests."""

from __future__ import annotations

import json
from pathlib import Path

from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_acquisition_types import (
    AcquisitionBinding,
    AcquisitionRecord,
    OwnedStartRequest,
)
from screenshot_tool.live_reservations import ReservationStore

OWNER = "owner-a"
GENERATION = "upstream-generation-1"


def raw_fields(**updates: object) -> dict[str, object]:
    values: dict[str, object] = {
        "schema_version": 1,
        "attempt_id": "attempt-1",
        "app_generation": "app-generation-1",
        "slot": 1,
        "expected_avd": "Pixel_9_Demos",
    }
    values.update(updates)
    return values


def start_request(**updates: object) -> OwnedStartRequest:
    return OwnedStartRequest.from_json(json.dumps(raw_fields(**updates)).encode())


def begin_attempt(store: AcquisitionStore, reservations: ReservationStore, folder: Path,
                  request: OwnedStartRequest | None = None, owner: str = OWNER,
                  generation: str = GENERATION) -> AcquisitionRecord:
    binding = AcquisitionBinding.for_folder(owner, request or start_request(), folder)
    with store.fence(reservations, owner, binding.request.attempt_id) as attempt:
        return attempt.begin(binding, generation)
