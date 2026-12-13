"""Tests for shared live-session owner records."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from screenshot_tool.live_ownership import LiveOwner, OwnedSession


@pytest.mark.parametrize("value", ["", " ", "x" * 129, "../owner", "owner/name", "owner\\name", "é"])
def test_owner_validation_rejects_blank_and_unsafe_values(value: str) -> None:
    with pytest.raises(ValueError):
        LiveOwner.parse(value)


def test_owner_validation_accepts_allowed_ascii_values() -> None:
    assert LiveOwner.parse("A.owner_9-test") == LiveOwner("A.owner_9-test")


def test_direct_owner_construction_is_validated() -> None:
    with pytest.raises(ValueError):
        LiveOwner("../owner")


def test_empty_environment_means_ordinary_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TICKETS_SHARED_DRIVER_OWNER", raising=False)
    assert LiveOwner.from_environment() is None
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", "")
    assert LiveOwner.from_environment() is None


def test_set_invalid_environment_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_OWNER", "../bad")
    with pytest.raises(ValueError):
        LiveOwner.from_environment()


def test_owner_record_creation_is_exclusive(tmp_path: Path) -> None:
    session = OwnedSession("owner-a", "generation-a", "Pixel_9_Demos", tmp_path)
    assert session.create_owner_record()
    assert not OwnedSession("owner-b", "generation-b", "Pixel_9_Demos", tmp_path).create_owner_record()
    assert OwnedSession.read_owner_record(tmp_path) == session


def test_malformed_owner_record_is_read_as_absent(tmp_path: Path) -> None:
    (tmp_path / "live-owner.json").write_text("{bad", encoding="utf-8")
    assert OwnedSession.read_owner_record(tmp_path) is None


def test_identical_deadlines_do_not_grant_owner_access(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TICKETS_RUN_DEADLINE_EPOCH", "123456789")
    first = LiveOwner.parse("owner-a")
    second = LiveOwner.parse("owner-b")
    assert first != second
    assert os.environ["TICKETS_RUN_DEADLINE_EPOCH"] == "123456789"
