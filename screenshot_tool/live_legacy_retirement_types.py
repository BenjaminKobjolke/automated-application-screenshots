"""Strict authorization and read-only evidence for the approved legacy session."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr, StringConstraints

LEGACY_OWNER = "4ffc5552d0d74cc2a2114636ceab398d"
LEGACY_GENERATION = "8e7d6b2c1aa54b2b84563466e726baa1"
LEGACY_FOLDER = "D:/CodexTemp/tickets-watcher/temp/tickets-mobile-ui-driver"
LEGACY_AVD = "Pixel_9_Demos"
LEGACY_SLOT = 1
LEGACY_AUTHORIZATION = "session-4170-Q5173"


class LegacyRetirementRequest(BaseModel):
    """The one explicitly authorized App tuple; no provider generation is guessed."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    schema_version: Literal[1]
    owner: StrictStr
    app_generation: StrictStr
    slot: StrictInt
    folder: StrictStr
    avd: StrictStr
    authorization: StrictStr

    def is_authorized(self) -> bool:
        return (
            self.owner == LEGACY_OWNER
            and self.app_generation == LEGACY_GENERATION
            and self.slot == LEGACY_SLOT
            and self.folder == LEGACY_FOLDER
            and self.avd == LEGACY_AVD
            and self.authorization == LEGACY_AUTHORIZATION
        )


@dataclass(frozen=True)
class LegacySnapshot:
    """Pinned, immutable source snapshot supplied by the trusted adapter."""

    schema_version: int
    owner: str
    app_generation: str
    slot: int
    folder: str
    avd: str
    state: str
    upstream_handle: str | None
    acquired_resources: tuple[str, ...]
    app_was_installed: bool | None
    network_enabled: bool | None
    rotation: str | None


@dataclass(frozen=True)
class LegacyRetirementEvidence:
    """Complete read-only adapter evidence; upstream generation stays explicitly unknown."""

    authorization: str
    attempt_ended: bool
    restoration_complete: bool
    journal_before: LegacySnapshot
    journal_after: LegacySnapshot
    provider_before: LegacySnapshot
    provider_after: LegacySnapshot
    declaration_complete: bool = True
    active_attempt: bool = False
    reservation_conflict: bool = False
    owner_conflict: bool = False
    recovery_conflict: bool = False
    acquisition_conflict: bool = False
    corrupt_evidence: bool = False
    upstream_generation: None = None


def validate_legacy_evidence(
    request: LegacyRetirementRequest, evidence: LegacyRetirementEvidence
) -> None:
    """Accept only the authorized, unchanged error tuple with proven absence prerequisites."""
    if not request.is_authorized() or evidence.authorization != LEGACY_AUTHORIZATION:
        raise ValueError("legacy_authorization_refused")
    if evidence.upstream_generation is not None:
        raise ValueError("legacy_upstream_generation_unknown")
    _validate_conflict_flags(evidence)
    if not evidence.attempt_ended:
        raise ValueError("legacy_attempt_active")
    if not evidence.restoration_complete:
        raise ValueError("legacy_restoration_pending")
    expected = LegacySnapshot(
        1, LEGACY_OWNER, LEGACY_GENERATION, LEGACY_SLOT, LEGACY_FOLDER,
        LEGACY_AVD, "error", None, (), None, None, None,
    )
    snapshots = (evidence.journal_before, evidence.journal_after,
                 evidence.provider_before, evidence.provider_after)
    _validate_snapshots(evidence, expected, snapshots)


def _validate_conflict_flags(evidence: LegacyRetirementEvidence) -> None:
    if evidence.corrupt_evidence:
        raise ValueError("legacy_evidence_corrupt")
    if not evidence.declaration_complete:
        raise ValueError("legacy_declaration_incomplete")
    if evidence.active_attempt:
        raise ValueError("legacy_attempt_active")
    if any((evidence.reservation_conflict, evidence.owner_conflict,
            evidence.recovery_conflict, evidence.acquisition_conflict)):
        raise ValueError("legacy_ownership_conflict")


def _validate_snapshots(
    evidence: LegacyRetirementEvidence,
    expected: LegacySnapshot,
    snapshots: tuple[LegacySnapshot, ...],
) -> None:
    if any(snapshot != expected for snapshot in snapshots):
        raise ValueError("legacy_snapshot_ambiguous")
    if evidence.journal_before != evidence.journal_after or evidence.provider_before != evidence.provider_after:
        raise ValueError("legacy_snapshot_changed")


SHA256_PATTERN = r"^[0-9a-f]{64}$"
RETIREMENT_REQUEST_MAX_BYTES = 16_384


class LegacyRestorationDeclaration(BaseModel):
    """The adapter's immutable restoration declaration; only explicit nulls mean nothing pending."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    complete: StrictBool
    app_was_installed: StrictBool | None
    network_enabled: StrictBool | None
    rotation: StrictStr | None


class LegacyJournalDeclaration(BaseModel):
    """Selected App-journal fields plus the digest of the exact journal bytes they came from."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    sha256: Annotated[StrictStr, StringConstraints(pattern=SHA256_PATTERN)]
    schema_version: StrictInt
    state: StrictStr
    upstream_handle: StrictStr | None
    acquired_resources: tuple[StrictStr, ...]


class LegacyRetirementCommand(BaseModel):
    """The strict `--retirement-request` file: tuple, ended attempt, declaration and pinned snapshots."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    schema_version: Literal[1]
    request: LegacyRetirementRequest
    attempt_ended: StrictBool
    restoration: LegacyRestorationDeclaration
    journal: LegacyJournalDeclaration
    provider_metadata_sha256: Annotated[StrictStr, StringConstraints(pattern=SHA256_PATTERN)]

    @classmethod
    def from_json(cls, raw: bytes) -> LegacyRetirementCommand:
        """Reject oversized files and duplicate keys before strict model validation."""
        if len(raw) > RETIREMENT_REQUEST_MAX_BYTES:
            raise ValueError("request_too_large")
        if not _no_duplicate_keys(raw):
            raise ValueError("duplicate_request_key")
        return cls.model_validate_json(raw)

    def snapshot(self) -> LegacySnapshot:
        """The declared source snapshot, bound to the request tuple."""
        request, journal, restoration = self.request, self.journal, self.restoration
        return LegacySnapshot(
            journal.schema_version, request.owner, request.app_generation, request.slot,
            request.folder, request.avd, journal.state, journal.upstream_handle,
            journal.acquired_resources, restoration.app_was_installed,
            restoration.network_enabled, restoration.rotation,
        )


def _no_duplicate_keys(raw: bytes) -> bool:
    import json

    duplicate = False

    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        nonlocal duplicate
        keys = [key for key, _ in items]
        duplicate = duplicate or len(keys) != len(set(keys))
        return dict(items)

    try:
        json.loads(raw, object_pairs_hook=pairs)
    except ValueError:
        return True  # let strict model validation report the malformed document
    return not duplicate
