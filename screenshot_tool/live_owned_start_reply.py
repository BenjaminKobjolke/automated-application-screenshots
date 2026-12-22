"""JSON replies of an owned start."""

from __future__ import annotations

import json
import sys
from typing import TextIO

from screenshot_tool.live_owned_cleanup_result import OwnedCleanupResult
from screenshot_tool.live_ownership import REASON_OCCUPIED


def write_response(
    response: dict[str, object], output: TextIO | None, exit_code: int
) -> int:
    """Write one compact JSON reply line and return the exit code."""
    stream = output if output is not None else sys.stdout
    stream.write(json.dumps(response, separators=(",", ":")) + "\n")
    stream.flush()
    return exit_code


def write_refusal(reason: str, output: TextIO | None) -> int:
    return write_response({"ok": False, "reason": reason}, output, 4)


def write_failure(
    response: dict[str, object], cleanup: OwnedCleanupResult, output: TextIO | None
) -> int:
    """Reply with a failed start, marking a clean refusal of a foreign emulator as occupied."""
    failure = _failure_response(response, cleanup)
    if cleanup.ok and _is_occupied_error(response.get("error")):
        failure["reason"] = REASON_OCCUPIED
        return write_response(failure, output, 4)
    return write_response(failure, output, 1)


def _failure_response(
    response: dict[str, object], cleanup: OwnedCleanupResult
) -> dict[str, object]:
    error = response.get("error")
    return {
        "ok": False,
        "error": error if isinstance(error, str) else "owned start failed",
        "cleanup": cleanup.to_data(),
    }


def _is_occupied_error(error: object) -> bool:
    """Return true for a daemon error text that reports a foreign or unusable emulator."""
    return isinstance(error, str) and any(
        marker in error
        for marker in (
            "occupied by an unowned emulator",
            "unreadable AVD name",
            "is not online",
        )
    )
