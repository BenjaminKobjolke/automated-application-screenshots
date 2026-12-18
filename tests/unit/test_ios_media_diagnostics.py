"""Host-side use of the app's diagnostics log: app identity, framework errors, network."""

from __future__ import annotations

from pathlib import Path

import pytest
from ios_media_helpers import SCREEN_COLORS, Harness, profile_data

from screenshot_tool.ios_media_profile import ProfileError, load_profile

LOG = "Library/Application Support/fixture_diagnostics.log"


def _harness(tmp_path: Path, start: str | None = "guest-v1", revision: str = "guest-v1") -> Harness:
    data = profile_data(fixture_revision=revision)
    data["app"]["diagnostics_log"] = LOG
    harness = Harness(tmp_path, data)
    container = tmp_path / "container"
    log = container / LOG
    harness.log = log  # type: ignore[attr-defined]
    harness.simctl.handlers["get_app_container"] = lambda _call: (0, f"{container}\n", "")
    launch = harness.simctl.handlers["launch"]

    def launch_with_log(call: list[str]) -> tuple[int, str, str]:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f"2026-12-18T08:00:00Z fixture-start {start}\n" if start else "")
        return launch(call)

    harness.simctl.handlers["launch"] = launch_with_log
    return harness


def _append(harness: Harness, line: str) -> None:
    with harness.log.open("a") as handle:  # type: ignore[attr-defined]
        handle.write(f"2026-12-18T08:00:01Z {line}\n")


def test_a_clean_fixture_run_records_its_refused_network_attempts(tmp_path: Path):
    harness = _harness(tmp_path)
    screenshot = harness.simctl.answer_default

    def screenshot_and_log(call: list[str]) -> tuple[int, str, str]:
        _append(harness, "network-refused https://api.example.com/v1/lists")
        return screenshot(call)

    harness.simctl.handlers["io"] = screenshot_and_log
    result = harness.batch().capture(harness.out)

    assert result.complete
    assert result.record.network_refused["en-US/APP_IPHONE_61"][0].endswith("/v1/lists")


def test_an_app_without_the_fixture_start_line_is_refused(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("screenshot_tool.ios_media_capture.MediaBatch.start_line_timeout", 0.2)
    harness = _harness(tmp_path, start=None)
    result = harness.batch().capture(harness.out)

    assert result.record.shots == []
    assert "no fixture start line" in result.record.failures[0]


def test_another_fixture_revision_is_refused(tmp_path: Path):
    harness = _harness(tmp_path, start="guest-v0")

    result = harness.batch().capture(harness.out)

    assert result.record.shots == []
    assert "runs fixture guest-v0, not the profile's guest-v1" in result.record.failures[0]


def test_a_flutter_error_while_a_scene_shows_rejects_that_shot(tmp_path: Path):
    harness = _harness(tmp_path)
    screenshot = harness.simctl.answer_default

    def overflow_on_edit(call: list[str]) -> tuple[int, str, str]:
        if harness.simctl.screen_color == SCREEN_COLORS["habit_edit"]:
            _append(harness, "flutter-error A RenderFlex overflowed by 12 pixels")
        return screenshot(call)

    harness.simctl.handlers["io"] = overflow_on_edit
    result = harness.batch().capture(harness.out)

    assert not result.complete
    assert {shot.scene for shot in result.record.shots} == {"01-home"}
    assert "RenderFlex overflowed" in result.record.failures[0]
    for locale in ("en-US", "de-DE"):
        assert not (
            result.run_directory / f"captures/{locale}/APP_IPHONE_61/02-habit-edit.png"
        ).exists()


def test_a_diagnostics_path_must_stay_inside_the_container(tmp_path: Path):
    harness = _harness(tmp_path)
    data = profile_data()
    for bad in ("../outside.log", "/var/log/system.log"):
        data["app"]["diagnostics_log"] = bad
        harness.profile_path.write_text(__import__("json").dumps(data))
        with pytest.raises(ProfileError, match="inside the data container"):
            load_profile(harness.profile_path)
