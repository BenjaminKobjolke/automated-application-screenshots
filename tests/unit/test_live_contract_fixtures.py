"""Pin the published adapter fixtures in docs/contract-fixtures to the delivered parsers and replies."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from screenshot_tool import live_acquisition_cli, live_owned_start_receipt
from screenshot_tool import live_legacy_retirement_cli as legacy_cli
from screenshot_tool import live_legacy_retirement_types as legacy_types
from screenshot_tool.live_acquisition_types import (
    AcquisitionBinding,
    AcquisitionRecord,
    AcquisitionState,
    CleanupScope,
    FolderInstance,
    OwnedStartRequest,
    RestorationEvidence,
    acquisition_envelope,
)
from screenshot_tool.live_legacy_retirement_source import JOURNAL_NAME, PROVIDER_METADATA_NAME
from screenshot_tool.live_legacy_retirement_types import LegacyRetirementCommand
from screenshot_tool.live_owned_cleanup import OwnedCleanupResult
from screenshot_tool.live_ownership import OWNER_ENV
from screenshot_tool.live_recovery_types import RecoveryReply, RecoveryRequest
from screenshot_tool.live_reservations import ReservationStore
from tests.unit.test_live_legacy_retirement import JOURNAL, METADATA, command
from tests.unit.test_live_legacy_retirement_cli import _fake_source

FIXTURES = Path(__file__).parents[2] / "docs" / "contract-fixtures"
CONTRACT_DOC = Path(__file__).parents[2] / "docs" / "LIVE_OWNED_START.md"
_START_REPLIES = (
    "owned-start-reply-refused-before-acquisition.json",
    "owned-start-reply-acquired-unresolved.json",
    "owned-start-reply-failed-upstream-released.json",
    "owned-start-result-reply-unknown.json",
    "owned-start-result-reply-restoration-complete.json",
)


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _record(envelope: dict[str, Any], request: OwnedStartRequest) -> AcquisitionRecord | None:
    if not envelope["recorded"]:
        return None
    folder = FolderInstance(**envelope["folder"])
    scope = envelope["cleanup_scope"]
    restoration = envelope["restoration"]
    return AcquisitionRecord(
        AcquisitionBinding(envelope["owner"], request, folder),
        envelope["upstream_generation"],
        AcquisitionState(envelope["state"]),
        envelope["serial"],
        None if scope is None else CleanupScope(scope),
        None if restoration is None else RestorationEvidence.from_mapping(restoration),
    )


def test_every_fixture_is_named_in_the_contract_document() -> None:
    document = CONTRACT_DOC.read_text(encoding="utf-8")
    assert sorted(path.name for path in FIXTURES.glob("*.json"))
    assert [path.name for path in FIXTURES.glob("*.json") if path.name not in document] == []


def test_request_fixtures_parse_with_the_delivered_strict_parsers() -> None:
    start = OwnedStartRequest.from_json((FIXTURES / "owned-start-request.json").read_bytes())
    RecoveryRequest.from_json((FIXTURES / "recovery-request.json").read_bytes())
    legacy = LegacyRetirementCommand.from_json((FIXTURES / "legacy-retirement-request.json").read_bytes())
    assert start.to_mapping() == _load("owned-start-request.json")
    assert legacy.request.is_authorized()


@pytest.mark.parametrize("name", _START_REPLIES)
def test_acquisition_envelopes_match_what_the_provider_builds(name: str) -> None:
    fixture = _load(name)
    reply, envelope = fixture["reply"], fixture["reply"]["acquisition"]
    request = OwnedStartRequest.from_mapping(envelope["request"])
    unrecorded = AcquisitionState(envelope["state"])

    rebuilt = acquisition_envelope(
        envelope["operation"], envelope["owner"], request, _record(envelope, request), unrecorded_state=unrecorded
    )

    assert rebuilt == envelope
    assert reply["ok"] is False  # a failed start and every replay stay ok=false
    if "cleanup" in reply:
        assert set(reply["cleanup"]) == set(OwnedCleanupResult(True, "noop", "x").to_data())
    if envelope["operation"] == "owned_start_result":
        replayed = envelope["recorded"]
        assert reply["reason"] == (
            live_acquisition_cli.REASON_RESULT_REPLAYED if replayed else live_acquisition_cli.REASON_RESULT_UNKNOWN
        )
        assert fixture["exit_code"] == (
            live_acquisition_cli.EXIT_REPLAYED if replayed else live_acquisition_cli.EXIT_UNKNOWN
        )
    else:
        assert fixture["exit_code"] in {live_owned_start_receipt.EXIT_FAILED, live_owned_start_receipt.EXIT_REFUSED}


def test_upstream_release_never_claims_restoration() -> None:
    upstream = _load("owned-start-reply-failed-upstream-released.json")["reply"]["acquisition"]
    restored = _load("owned-start-result-reply-restoration-complete.json")["reply"]["acquisition"]
    assert (upstream["released"], upstream["restoration_complete"]) == (True, False)
    assert (restored["released"], restored["restoration_complete"]) == (True, True)


def test_recovery_reply_fixture_is_a_valid_recovery_reply() -> None:
    fixture = _load("recovery-reply-restoration-complete.json")
    reply = RecoveryReply.model_validate_json(json.dumps(fixture["reply"]))
    assert (fixture["exit_code"], reply.released, reply.restoration_complete) == (0, True, True)


def test_legacy_reply_fixtures_match_the_delivered_cli_replies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = tmp_path / "session"
    session.mkdir()
    (session / JOURNAL_NAME).write_bytes(JOURNAL)
    (session / PROVIDER_METADATA_NAME).write_bytes(METADATA)
    monkeypatch.setattr(legacy_types, "LEGACY_FOLDER", str(session.resolve()))
    monkeypatch.setenv(OWNER_ENV, legacy_types.LEGACY_OWNER)
    request = tmp_path / "retirement.json"
    request.write_text(command(session).model_dump_json(), encoding="utf-8")
    output = io.StringIO()

    code = legacy_cli.retire_legacy_cli(str(session), str(request), output=output,
                                        reservations=ReservationStore(tmp_path / "reservations"),
                                        source_factory=_fake_source)

    actual = json.loads(output.getvalue())
    retired, refused = _load("legacy-retirement-reply-retired.json"), _load("legacy-retirement-reply-refused.json")
    assert (retired["exit_code"], set(retired["reply"])) == (code, set(actual))
    assert set(retired["reply"]["receipt"]) == set(actual["receipt"])
    assert retired["reply"]["receipt"]["upstream_generation"] is None
    assert retired["reply"]["receipt"]["contract"] == actual["receipt"]["contract"]
    assert refused["exit_code"] == legacy_cli.EXIT_REFUSED
    assert refused["reply"]["reason"] in legacy_cli._PUBLIC_REASONS
    assert set(refused["reply"]) == set(actual) - {"receipt"}
