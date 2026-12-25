"""Durable, fenced completion evidence for the one approved legacy App tuple."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from screenshot_tool.file_lock import file_lock
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_legacy_retirement_receipt import (
    STAGE_PREPARED,
    STAGE_RETIRED,
    LegacyRetirementReceipt,
    read_receipt,
    write_receipt,
)
from screenshot_tool.live_legacy_retirement_source import SourceObservation
from screenshot_tool.live_legacy_retirement_types import (
    LegacyRetirementEvidence,
    LegacyRetirementRequest,
    validate_legacy_evidence,
)
from screenshot_tool.live_reservations import ReservationStore

ACTION_RETIRED = "retired"
ACTION_ALREADY_RETIRED = "already_retired"


@dataclass(frozen=True)
class LegacyRetirementResult:
    """The durable receipt and whether this call retired the metadata or found it retired."""

    receipt: LegacyRetirementReceipt
    action: str


class RetirementSource(Protocol):
    """Fresh observations plus exact metadata removal; see live_legacy_retirement_source."""

    def collect(self) -> SourceObservation: ...

    def retire_metadata(self) -> None: ...


class LegacyRetirementCoordinator:
    """Serialize, recheck and durably record exact authorized retirement under the lifecycle lock."""

    def __init__(self, reservations: ReservationStore, acquisitions: AcquisitionStore) -> None:
        self.reservations = reservations
        self.directory = acquisitions.directory / "legacy-retirements"

    def retire(
        self,
        request: LegacyRetirementRequest,
        source: RetirementSource,
        *,
        interrupt_after: str | None = None,
    ) -> LegacyRetirementResult:
        """Persist the receipt before removing metadata; only the same receipt may finish a retry."""
        if not request.is_authorized():
            raise ValueError("legacy_authorization_refused")  # before any lock, probe or read
        preliminary_digest = _observation_digest(_validated(request, source))
        request_digest = _digest(request.model_dump(mode="json"))
        path = self.directory / f"retirement-{request_digest}.json"
        # The shared lifecycle lock also serializes owned starts and recovery for every AVD.
        with self.reservations.owned_cleanup_lock(), file_lock(path.with_suffix(".lock")):
            existing = read_receipt(path)
            observed = _validated(request, source)
            evidence_digest = _observation_digest(observed)
            if existing is not None:
                return _resume(existing, path, request_digest, evidence_digest, observed, source)
            if not observed.provider_present:
                raise ValueError("legacy_metadata_absent")
            if evidence_digest != preliminary_digest:
                raise ValueError("legacy_snapshot_changed")
            receipt = _receipt(request, request_digest, evidence_digest, observed)
            write_receipt(path, receipt, stage=STAGE_PREPARED)
            if interrupt_after == "receipt":
                raise RuntimeError("injected_interruption")
            source.retire_metadata()
            if interrupt_after == "metadata":
                raise RuntimeError("injected_interruption")
            write_receipt(path, receipt, stage=STAGE_RETIRED)
            return LegacyRetirementResult(receipt, ACTION_RETIRED)


def _validated(request: LegacyRetirementRequest, source: RetirementSource) -> SourceObservation:
    observed = source.collect()
    validate_legacy_evidence(request, observed.evidence)
    return observed


def _resume(
    existing: tuple[LegacyRetirementReceipt, str],
    path: Path,
    request_digest: str,
    evidence_digest: str,
    observed: SourceObservation,
    source: RetirementSource,
) -> LegacyRetirementResult:
    receipt, stage = existing
    if receipt.request_digest != request_digest or receipt.evidence_digest != evidence_digest:
        raise ValueError("legacy_receipt_stale")
    if stage == STAGE_RETIRED:
        if observed.provider_present:
            raise ValueError("legacy_receipt_stale")
        return LegacyRetirementResult(receipt, ACTION_ALREADY_RETIRED)
    source.retire_metadata()
    write_receipt(path, receipt, stage=STAGE_RETIRED)
    return LegacyRetirementResult(receipt, ACTION_RETIRED)


def _receipt(
    request: LegacyRetirementRequest,
    request_digest: str,
    evidence_digest: str,
    observed: SourceObservation,
) -> LegacyRetirementReceipt:
    return LegacyRetirementReceipt(
        1, request_digest, evidence_digest, request.owner, request.app_generation,
        request.slot, observed.folder.path, request.avd, request.authorization,
        observed.folder.device, observed.folder.inode, observed.journal_sha256,
        observed.provider_metadata_sha256,
    )


def _observation_digest(observed: SourceObservation) -> str:
    # Presence is excluded so a retry after metadata removal still matches the same receipt.
    return _digest({"evidence": _evidence_data(observed.evidence), "pins": observed.pins()})


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _evidence_data(evidence: LegacyRetirementEvidence) -> dict[str, object]:
    def snapshot(value: object) -> dict[str, object]:
        return value.__dict__  # immutable dataclass with scalar/tuple fields

    return {
        "authorization": evidence.authorization,
        "attempt_ended": evidence.attempt_ended,
        "restoration_complete": evidence.restoration_complete,
        "journal_before": snapshot(evidence.journal_before),
        "journal_after": snapshot(evidence.journal_after),
        "provider_before": snapshot(evidence.provider_before),
        "provider_after": snapshot(evidence.provider_after),
        "declaration_complete": evidence.declaration_complete,
        "active_attempt": evidence.active_attempt,
        "reservation_conflict": evidence.reservation_conflict,
        "owner_conflict": evidence.owner_conflict,
        "recovery_conflict": evidence.recovery_conflict,
        "acquisition_conflict": evidence.acquisition_conflict,
        "corrupt_evidence": evidence.corrupt_evidence,
        "upstream_generation": evidence.upstream_generation,
    }
