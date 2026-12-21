"""CLI boundary tests for --live-retire-legacy-owned; synthetic folders only."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from screenshot_tool import live_legacy_retirement_cli as cli
from screenshot_tool import live_legacy_retirement_types as types
from screenshot_tool import live_main
from screenshot_tool.live_legacy_retirement_proof import LegacyAbsenceProbe
from screenshot_tool.live_legacy_retirement_source import (
    JOURNAL_NAME,
    PROVIDER_METADATA_NAME,
    LegacyRetirementSource,
)
from screenshot_tool.live_ownership import OWNER_ENV
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.main import build_parser
from tests.unit.test_live_legacy_retirement import JOURNAL, METADATA, command


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    session = tmp_path / "session"
    session.mkdir()
    (session / JOURNAL_NAME).write_bytes(JOURNAL)
    (session / PROVIDER_METADATA_NAME).write_bytes(METADATA)
    monkeypatch.setattr(types, "LEGACY_FOLDER", str(session.resolve()))
    monkeypatch.setenv(OWNER_ENV, types.LEGACY_OWNER)
    return session


def _request_file(tmp_path: Path, folder: Path) -> Path:
    path = tmp_path / "retirement.json"
    path.write_text(command(folder).model_dump_json(), encoding="utf-8")
    return path


def _fake_source(cmd, path: Path, store: ReservationStore) -> LegacyRetirementSource:
    return LegacyRetirementSource(cmd, path, store, probe=LegacyAbsenceProbe(lambda _avd: [], lambda _host, _port: True),
                                  adb_devices=dict, pid_exists=lambda _pid: False,
                                  server_processes=lambda _folder: ())


def _run(folder: Path, request: Path, tmp_path: Path) -> tuple[int, dict[str, object]]:
    output = io.StringIO()
    code = cli.retire_legacy_cli(str(folder), str(request), output=output,
                                 reservations=ReservationStore(tmp_path / "reservations"),
                                 source_factory=_fake_source)
    return code, json.loads(output.getvalue())


def test_success_reply_carries_legacy_receipt_with_null_upstream_generation(tmp_path, folder) -> None:
    request = _request_file(tmp_path, folder)
    code, reply = _run(folder, request, tmp_path)
    assert code == cli.EXIT_RETIRED
    assert reply["ok"] is True and reply["action"] == "retired"
    receipt = reply["receipt"]
    assert isinstance(receipt, dict)
    assert receipt["upstream_generation"] is None
    assert receipt["contract"] == "legacy_owned_retirement"
    code, reply = _run(folder, request, tmp_path)
    assert (code, reply["action"]) == (cli.EXIT_RETIRED, "already_retired")
    assert (folder / JOURNAL_NAME).read_bytes() == JOURNAL


@pytest.mark.parametrize(
    "raw",
    [
        b"{}",
        b'{"schema_version":1,"schema_version":1}',
        b"x" * 20_000,
    ],
)
def test_invalid_request_files_exit_2(tmp_path, folder, raw: bytes) -> None:
    request = tmp_path / "bad.json"
    request.write_bytes(raw)
    code, reply = _run(folder, request, tmp_path)
    assert (code, reply["reason"]) == (cli.EXIT_INVALID, "invalid_request")
    assert (folder / PROVIDER_METADATA_NAME).read_bytes() == METADATA


def test_guessed_upstream_generation_is_an_invalid_request(tmp_path, folder) -> None:
    data = json.loads(command(folder).model_dump_json())
    data["request"]["upstream_generation"] = "c" * 32
    request = tmp_path / "guess.json"
    request.write_text(json.dumps(data), encoding="utf-8")
    assert _run(folder, request, tmp_path)[0] == cli.EXIT_INVALID


def test_wrong_owner_is_refused(tmp_path, folder, monkeypatch) -> None:
    monkeypatch.setenv(OWNER_ENV, "f" * 32)
    code, reply = _run(folder, _request_file(tmp_path, folder), tmp_path)
    assert (code, reply["reason"]) == (cli.EXIT_REFUSED, "owner_mismatch")
    assert (folder / PROVIDER_METADATA_NAME).exists()


def test_absence_failure_has_sanitized_reason(tmp_path, folder) -> None:
    def live_pid(cmd, path, store):
        source = _fake_source(cmd, path, store)
        source.pid_exists = lambda _pid: True
        return source

    output = io.StringIO()
    code = cli.retire_legacy_cli(str(folder), str(_request_file(tmp_path, folder)), output=output,
                                 reservations=ReservationStore(tmp_path / "reservations"), source_factory=live_pid)
    assert (code, json.loads(output.getvalue())["reason"]) == (cli.EXIT_REFUSED, "legacy_absence_unproven")


@pytest.mark.parametrize(
    "argv",
    [
        ["--live-retire-legacy-owned", "f"],
        ["--retirement-request", "r.json"],
        ["--live-retire-legacy-owned", "f", "--retirement-request", "r", "--config", "c.json"],
        ["--live-retire-legacy-owned", "f", "--retirement-request", "r", "--expected-generation", "g"],
        ["--live-retire-legacy-owned", "f", "--retirement-request", "r", "--live-status"],
    ],
)
def test_invalid_argument_combinations_are_rejected(argv: list[str]) -> None:
    parser = build_parser()
    with pytest.raises(SystemExit):
        live_main.validate_args(parser, parser.parse_args(argv))


def test_valid_arguments_dispatch_as_one_shot() -> None:
    parser = build_parser()
    args = parser.parse_args(["--live-retire-legacy-owned", "f", "--retirement-request", "r.json"])
    live_main.validate_args(parser, args)
    assert live_main.is_one_shot(args)
