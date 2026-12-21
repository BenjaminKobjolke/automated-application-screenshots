"""Synthetic tests for the narrowly authorized legacy evidence contract."""

from dataclasses import replace

import pytest

from screenshot_tool.live_legacy_retirement_types import (
    LEGACY_AUTHORIZATION,
    LEGACY_AVD,
    LEGACY_FOLDER,
    LEGACY_GENERATION,
    LEGACY_OWNER,
    LEGACY_SLOT,
    LegacyRetirementEvidence,
    LegacyRetirementRequest,
    LegacySnapshot,
    validate_legacy_evidence,
)


@pytest.fixture
def evidence() -> LegacyRetirementEvidence:
    snapshot = LegacySnapshot(
        1, LEGACY_OWNER, LEGACY_GENERATION, LEGACY_SLOT, LEGACY_FOLDER,
        LEGACY_AVD, "error", None, (), None, None, None,
    )
    return LegacyRetirementEvidence(
        LEGACY_AUTHORIZATION, True, True, snapshot, snapshot, snapshot, snapshot
    )


@pytest.fixture
def legacy_request() -> LegacyRetirementRequest:
    return LegacyRetirementRequest(
        schema_version=1, owner=LEGACY_OWNER, app_generation=LEGACY_GENERATION,
        slot=LEGACY_SLOT, folder=LEGACY_FOLDER, avd=LEGACY_AVD,
        authorization=LEGACY_AUTHORIZATION,
    )


def test_accepts_authorized_synthetic_unchanged_snapshot(legacy_request, evidence):
    validate_legacy_evidence(legacy_request, evidence)


@pytest.mark.parametrize("field,value", [
    ("authorization", "other"), ("app_generation", "f" * 32),
    ("slot", 2), ("avd", "Other_AVD"),
])
def test_refuses_wrong_authorization_tuple(legacy_request, evidence, field, value):
    with pytest.raises(ValueError):
        validate_legacy_evidence(legacy_request.model_copy(update={field: value}), evidence)


@pytest.mark.parametrize("field,value,reason", [
    ("attempt_ended", False, "legacy_attempt_active"),
    ("restoration_complete", False, "legacy_restoration_pending"),
    ("authorization", "other", "legacy_authorization_refused"),
])
def test_refuses_missing_authority_or_pending_work(legacy_request, evidence, field, value, reason):
    with pytest.raises(ValueError, match=reason):
        validate_legacy_evidence(legacy_request, replace(evidence, **{field: value}))


def test_refuses_changed_or_ambiguous_snapshot(legacy_request, evidence):
    altered = replace(evidence.provider_after, state="ready")
    with pytest.raises(ValueError, match="legacy_snapshot_ambiguous"):
        validate_legacy_evidence(legacy_request, replace(evidence, provider_after=altered))


@pytest.mark.parametrize("field,reason", [
    ("declaration_complete", "legacy_declaration_incomplete"),
    ("active_attempt", "legacy_attempt_active"),
    ("reservation_conflict", "legacy_ownership_conflict"),
    ("owner_conflict", "legacy_ownership_conflict"),
    ("recovery_conflict", "legacy_ownership_conflict"),
    ("acquisition_conflict", "legacy_ownership_conflict"),
    ("corrupt_evidence", "legacy_evidence_corrupt"),
])
def test_refuses_incomplete_or_conflicting_evidence(legacy_request, evidence, field, reason):
    value = field != "declaration_complete"
    with pytest.raises(ValueError, match=reason):
        validate_legacy_evidence(legacy_request, replace(evidence, **{field: value}))
