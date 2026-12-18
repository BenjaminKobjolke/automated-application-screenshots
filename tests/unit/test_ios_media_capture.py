"""Store-media batch capture: receipts, failures, resume and simulator restore."""

from pathlib import Path

import pytest
from fake_simctl import PRO_UDID
from ios_media_helpers import Harness

from screenshot_tool.ios_media_run import load_run
from screenshot_tool.ios_media_validate import validate_run
from screenshot_tool.live_types import LiveError


def test_run_captures_every_locale_and_scene_with_receipts(tmp_path: Path):
    harness = Harness(tmp_path)

    result = harness.batch().capture(harness.out)

    assert result.complete
    shots = {shot.key: shot for shot in load_run(result.run_directory).shots}
    assert set(shots) == {
        (locale, "APP_IPHONE_61", scene)
        for locale in ("en-US", "de-DE")
        for scene in ("01-home", "02-habit-edit")
    }
    home_de = shots[("de-DE", "APP_IPHONE_61", "01-home")]
    assert home_de.file == "captures/de-DE/APP_IPHONE_61/01-home.png"
    assert home_de.matched_text == ("Morgenspaziergang",)
    assert (home_de.width, home_de.height) == (1206, 2622)
    assert validate_run(harness.profile(), result.run_directory) == []


def test_each_locale_is_a_fresh_install_launched_in_its_language(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.batch().capture(harness.out)

    launches = harness.calls("launch")
    assert [call[-4:] for call in launches] == [
        ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"],
        ["-AppleLanguages", "(de)", "-AppleLocale", "de_DE"],
    ]
    assert len(harness.calls("uninstall")) == 2 and len(harness.calls("install")) == 2


def test_simulator_changes_are_restored_and_only_an_owned_boot_is_shut_down(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.simctl.content_size = "extra-large"
    before = dict(harness.simctl.global_defaults)
    harness.batch().capture(harness.out)

    assert harness.calls("status_bar")[-1] == ["status_bar", PRO_UDID, "clear"]
    assert ["ui", PRO_UDID, "appearance", "dark"] in harness.calls("ui")
    assert harness.simctl.content_size == "extra-large"
    assert harness.simctl.global_defaults == before
    assert harness.simctl.calls[-1] == ["shutdown", PRO_UDID]  # booted by the batch


def test_failed_scene_ends_its_locale_but_other_locales_still_run(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.hidden = {"Heute"}

    result = harness.batch().capture(harness.out)

    assert not result.complete
    assert len(result.record.failures) == 1
    assert result.record.failures[0].startswith("de-DE/APP_IPHONE_61/02-habit-edit:")
    assert len(result.record.shots) == 3
    issues = validate_run(harness.profile(), result.run_directory)
    assert "de-DE/APP_IPHONE_61/02-habit-edit: not captured" in issues


def test_resume_captures_only_the_missing_shots(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.hidden = {"Heute"}
    first = harness.batch().capture(harness.out)
    harness.hidden = set()
    screenshots_before = len(harness.calls("io"))

    resumed = harness.batch().capture(harness.out, resume_run_id=first.record.run_id)

    assert resumed.complete
    assert resumed.run_directory == first.run_directory
    assert len(harness.calls("io")) - screenshots_before == 1
    assert validate_run(harness.profile(), resumed.run_directory) == []


def test_resume_refuses_a_changed_profile(tmp_path: Path):
    harness = Harness(tmp_path)
    first = harness.batch().capture(harness.out)
    harness.profile_path.write_text(
        harness.profile_path.read_text().replace("1.0.0", "1.0.1"), encoding="utf-8"
    )

    with pytest.raises(LiveError, match="profile changed"):
        harness.batch().capture(harness.out, resume_run_id=first.record.run_id)


def test_capture_of_the_wrong_display_size_is_refused(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.simctl.screenshot_size = (1320, 2868)  # a Pro Max in the 6.1" slot

    result = harness.batch().capture(harness.out, locales=["en-US"])

    assert not result.record.shots
    assert "does not fit APP_IPHONE_61" in result.record.failures[0]
    assert not list((result.run_directory / "captures").rglob("*.png"))
