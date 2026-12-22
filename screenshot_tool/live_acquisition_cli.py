"""Command-line boundary for owned-start requests and config-independent result replay."""

from __future__ import annotations

import json
from pathlib import Path

from screenshot_tool.live_acquisition_records import public_reason
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_acquisition_types import (
    OPERATION_OWNED_START_RESULT,
    REASON_INVALID_REQUEST,
    OwnedStartRequest,
    acquisition_envelope,
)
from screenshot_tool.live_ownership import REASON_INVALID_OWNER, LiveOwner
from screenshot_tool.live_reservations import ReservationStore

REASON_RESULT_REPLAYED = "attempt_result_replayed"
REASON_RESULT_UNKNOWN = "attempt_result_unknown"
EXIT_REPLAYED = 0
EXIT_UNKNOWN = 3
EXIT_REFUSED = 4


def read_request(path: str) -> OwnedStartRequest | None:
    """Read and strictly validate a request file, or print a sanitized refusal and return None."""
    try:
        return OwnedStartRequest.from_json(Path(path).read_bytes())
    except ValueError as error:
        reason = str(error) or REASON_INVALID_REQUEST
    except OSError:
        reason = REASON_INVALID_REQUEST
    _print({"ok": False, "reason": reason})
    return None


def replay_owned_start(folder: str, request_path: str) -> int:
    """Return stored evidence for the original attempt; never launch and never adopt status."""
    try:
        owner = LiveOwner.from_environment()
    except ValueError:
        owner = None
    if owner is None:
        _print({"ok": False, "reason": REASON_INVALID_OWNER})
        return EXIT_REFUSED
    request = read_request(request_path)
    if request is None:
        return EXIT_REFUSED
    try:
        reply = AcquisitionStore.for_reservations(ReservationStore()).replay(owner.value, request, Path(folder))
    except (ValueError, OSError) as error:
        _print({"ok": False, "reason": public_reason(error)})
        return EXIT_REFUSED
    replayed = reply.record is not None
    _print({
        # Replay reports evidence only; it never claims that a start succeeded.
        "ok": False,
        "reason": REASON_RESULT_REPLAYED if replayed else REASON_RESULT_UNKNOWN,
        "acquisition": acquisition_envelope(OPERATION_OWNED_START_RESULT, owner.value, request, reply.record),
    })
    return EXIT_REPLAYED if replayed else EXIT_UNKNOWN


def _print(data: dict[str, object]) -> None:
    print(json.dumps(data, separators=(",", ":")))
