"""Integration coverage for retrying a live start when Flutter exits before app.started."""

from __future__ import annotations

from pathlib import Path

import pytest

from screenshot_tool.live_session import LiveError, LiveSession


@pytest.fixture
def early_exits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    counter = tmp_path / "early_exits"
    monkeypatch.setenv("FLUTTER_FAKE_EARLY_EXITS", str(counter))
    return counter


def test_start_recovers_after_one_early_exit(live_session: LiveSession, early_exits: Path):
    early_exits.write_text("1")

    live_session.start()

    assert live_session.screens()
    assert early_exits.read_text() == "0"


def test_start_reports_exit_after_two_early_exits(live_session: LiveSession, early_exits: Path):
    early_exits.write_text("2")

    with pytest.raises(LiveError) as raised:
        live_session.start()

    assert raised.value.message == "Flutter exited before reporting app.started"
    assert "DevFSException" in raised.value.output
