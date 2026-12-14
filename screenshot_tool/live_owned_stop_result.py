"""Legacy-shaped stop-owned response and its exit codes."""

from __future__ import annotations

from dataclasses import dataclass

from screenshot_tool.live_owned_recovery import RecoveryResult
from screenshot_tool.live_recovery_types import RecoveryAction


@dataclass(frozen=True)
class StopOwnedResult:
    """Legacy-shaped result and exit code for --live-stop-owned."""

    ok: bool
    action: str
    reason: str
    exit_code: int

    @property
    def schema_version(self) -> int:
        """Version of the stop-owned command's stable JSON shape."""
        return 1

    def to_data(self) -> dict[str, object]:
        """Return the four-field credential-free legacy response."""
        return {
            "ok": self.ok,
            "schema_version": self.schema_version,
            "action": self.action,
            "reason": self.reason,
        }


def from_recovery(result: RecoveryResult) -> StopOwnedResult:
    """Translate a recovery reply into the stop-owned response."""
    reply = result.reply
    if reply.action is RecoveryAction.STOPPED:
        return StopOwnedResult(True, "stopped", reply.reason.value, 0)
    if reply.action is RecoveryAction.NOOP:
        return StopOwnedResult(True, "noop", "already_recovered", 0)
    return StopOwnedResult(False, "failed", reply.reason.value, 1)


def failed(reason: str) -> StopOwnedResult:
    """Refusal or failure with exit code 1."""
    return StopOwnedResult(False, "failed", reason, 1)


def invalid(reason: str) -> StopOwnedResult:
    """Invalid caller input with exit code 2."""
    return StopOwnedResult(False, "failed", reason, 2)
