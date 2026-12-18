"""The run environment binds uncommitted work, and a run keeps one status-bar date."""

from __future__ import annotations

import json
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest
from ios_media_helpers import Harness

from screenshot_tool.ios_media_capture import MediaBatch
from screenshot_tool.ios_media_environment import check_same, source_revision
from screenshot_tool.live_types import LiveError
from screenshot_tool.ios_simulator import SimulatorInventory


def _git(directory: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(directory), *args], check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "tool.py").write_text("one\n")
    _git(repo, "add", "tool.py")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "c")
    return repo


def test_a_clean_checkout_is_its_commit(checkout: Path):
    assert "+" not in source_revision(checkout)


def test_each_further_uncommitted_edit_is_a_different_environment(checkout: Path):
    (checkout / "tool.py").write_text("two\n")
    first = source_revision(checkout)
    (checkout / "tool.py").write_text("three\n")
    second = source_revision(checkout)

    assert "+dirty-" in first and "+dirty-" in second and first != second


def test_untracked_files_and_their_bytes_count(checkout: Path):
    (checkout / "new.py").write_text("a\n")
    first = source_revision(checkout)
    (checkout / "new.py").write_text("b\n")

    assert "+dirty-" in first and source_revision(checkout) != first


def test_a_subfolder_caller_sees_every_untracked_edit_in_the_repository(checkout: Path):
    sub = checkout / "sub"
    sub.mkdir()
    (sub / "u.txt").write_text("a\n")
    (checkout / "elsewhere.dart").write_text("x\n")
    first = source_revision(sub)
    (sub / "u.txt").write_text("b\n")
    second = source_revision(sub)
    (checkout / "elsewhere.dart").write_text("y\n")

    assert len({first, second, source_revision(sub)}) == 3


def test_a_failing_git_status_is_never_reported_clean(checkout: Path):
    def command(args: list[str]) -> str:
        return "abc123\n" if "rev-parse" in args else ""

    assert source_revision(checkout, command) == "abc123+unverified"


def test_an_unverified_revision_never_matches_itself_on_resume():
    """Two failed `git status` calls prove nothing about what changed in between."""
    recorded = {"tool_revision": "abc123+unverified", "xcode": "26.2 (17C52)"}

    with pytest.raises(LiveError, match="could not be verified"):
        check_same(recorded, dict(recorded), "the capture environment")


def test_fetching_or_pushing_does_not_change_the_dirty_hash(checkout: Path):
    """The branch line's ahead/behind counts are not part of the source."""
    status = "## feat/x...origin/feat/x [ahead {}]\n M tool.py\n"
    calls = {"n": 1}

    def command(args: list[str]) -> str:
        if "status" in args:
            return status.format(calls["n"])
        return "abc123\n" if "rev-parse" in args else "diff\n"

    first = source_revision(checkout, command)
    calls["n"] = 2
    assert source_revision(checkout, command) == first


def test_a_latin1_change_does_not_stop_a_run(checkout: Path):
    (checkout / "tool.py").write_bytes(b"caf\xe9\n")

    assert "+dirty-" in source_revision(checkout)


def test_a_run_that_crosses_midnight_keeps_its_recorded_date(tmp_path: Path):
    harness = Harness(tmp_path)
    days = iter(date(2026, 12, 18) + timedelta(days=n) for n in range(100))
    batch = MediaBatch(
        harness.profile(), SimulatorInventory(harness.simctl), harness._server, lambda: next(days)
    )

    result = batch.capture(harness.out)

    recorded = json.loads((result.run_directory / "run.json").read_text())
    assert recorded["environment"]["status_bar"]["date"] == "2026-12-18"
    overrides = [c for c in harness.calls("status_bar") if c[-1] != "clear"]
    instants = {c[c.index("--time") + 1][:10] for c in overrides}
    assert len(overrides) >= 2 and len(instants) == 1
