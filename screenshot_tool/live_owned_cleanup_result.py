"""Typed public result of the stop-owned lifecycle command."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OwnedCleanupResult:
    """Typed result for the stop-owned lifecycle command."""

    ok: bool
    action: str
    reason: str

    @property
    def schema_version(self) -> int:
        """Version of the public JSON response contract."""
        return 1

    @property
    def exit_code(self) -> int:
        """Map successful cleanup/no-op and failed cleanup to process exit codes."""
        return 0 if self.ok else 1

    def to_data(self) -> dict[str, object]:
        """Return the credential-free command response shape."""
        return {
            "ok": self.ok,
            "schema_version": self.schema_version,
            "action": self.action,
            "reason": self.reason,
        }
