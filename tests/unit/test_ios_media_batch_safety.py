"""Store-media batch safety: dedicated simulators, one build per run, honest results."""

import json
from pathlib import Path

import pytest
from fake_simctl import PRO_UDID, RUNTIME, FakeSimctl, device
from ios_media_helpers import Harness, profile_data

from screenshot_tool.ios_media_resume import failure
from screenshot_tool.ios_media_run import load_run, save_run
from screenshot_tool.ios_media_validate import validate_run
from screenshot_tool.live_types import LiveError

OTHER_UDID = "0D6C4B5A-1111-2222-3333-444455556666"


def test_a_simulator_without_the_dedicated_prefix_is_never_touched(tmp_path: Path):
    data = profile_data(devices={"APP_IPHONE_61": {"simulator": "iPhone 17 Pro"}})
    harness = Harness(tmp_path, data)
    harness.simctl.devices = {RUNTIME: [device(PRO_UDID, "iPhone 17 Pro")]}

    result = harness.batch().capture(harness.out)

    assert "is not dedicated to media" in result.record.failures[0]
    assert result.record.failures[0].startswith("*/APP_IPHONE_61:")
    assert [call[0] for call in harness.simctl.calls] == ["list"]
    assert not result.complete


def test_resume_refuses_a_rebuilt_app(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.hidden = {"Heute"}
    first = harness.batch().capture(harness.out)
    (harness.profile().app_bundle / "Runner").write_bytes(b"build 2")

    with pytest.raises(LiveError, match="app was rebuilt"):
        harness.batch().capture(harness.out, resume_run_id=first.record.run_id)


def test_resume_refuses_another_simulator_for_the_same_slot(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.hidden = {"Heute"}
    first = harness.batch().capture(harness.out)
    harness.hidden = set()
    harness.simctl.devices = {RUNTIME: [device(OTHER_UDID, "Media Pro")]}

    resumed = harness.batch().capture(harness.out, resume_run_id=first.record.run_id)

    assert "used another simulator for APP_IPHONE_61" in resumed.record.failures[0]
    assert not resumed.complete


def test_unknown_slot_or_locale_filter_is_an_error_not_an_empty_success(tmp_path: Path):
    harness = Harness(tmp_path)
    with pytest.raises(LiveError, match="not in the profile: APP_IPHONE61"):
        harness.batch().capture(harness.out, slots=["APP_IPHONE61"])
    with pytest.raises(LiveError, match="not in the profile: de-AT"):
        harness.batch().capture(harness.out, locales=["de-AT"])
    assert not (harness.out / "runs").exists()


def test_a_filtered_run_is_not_complete(tmp_path: Path):
    harness = Harness(tmp_path)

    result = harness.batch().capture(harness.out, locales=["en-US"])

    assert not result.record.failures
    assert not result.complete
    assert result.missing == ("de-DE/APP_IPHONE_61/01-home", "de-DE/APP_IPHONE_61/02-habit-edit")


def test_setup_failure_is_recorded_and_an_owned_boot_is_shut_down(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.simctl.handlers["ui"] = lambda _call: (1, "", "ui service unavailable")

    result = harness.batch().capture(harness.out)

    assert result.record.failures == [
        "*/APP_IPHONE_61: simctl appearance on Media Pro failed: ui service unavailable"
    ]
    assert harness.calls("shutdown") == [["shutdown", PRO_UDID]]
    assert load_run(result.run_directory).failures == result.record.failures


def test_resume_keeps_failures_outside_its_filter(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.hidden = {"Heute"}
    first = harness.batch().capture(harness.out)

    resumed = harness.batch().capture(
        harness.out, resume_run_id=first.record.run_id, locales=["en-US"]
    )

    assert resumed.record.failures == first.record.failures


def test_resume_removes_temporary_files_of_a_killed_run(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.hidden = {"Heute"}
    first = harness.batch().capture(harness.out)
    folder = first.run_directory / "captures" / "de-DE" / "APP_IPHONE_61"
    (folder / ".02-habit-edit.ab12.checking.png").write_bytes(b"x")
    (folder / ".notes.png").write_bytes(b"keep")
    harness.hidden = set()

    harness.batch().capture(harness.out, resume_run_id=first.record.run_id)

    assert not (folder / ".02-habit-edit.ab12.checking.png").exists()
    assert (folder / ".notes.png").exists()


def test_failure_lines_hold_no_machine_paths(tmp_path: Path):
    harness = Harness(tmp_path)

    def refuse_install(call: list[str]) -> tuple[int, str, str]:
        return 1, "", f"Failed to install {call[-1]} from {Path.home()}/Library"

    harness.simctl.handlers["install"] = refuse_install
    result = harness.batch().capture(harness.out, locales=["en-US"])

    assert str(Path.home()) not in json.dumps(result.record.failures)


def test_validation_refuses_duplicate_images_and_mixed_simulators(tmp_path: Path):
    harness = Harness(tmp_path)
    result = harness.batch().capture(harness.out)
    record = load_run(result.run_directory)
    home = record.receipt("en-US", "APP_IPHONE_61", "01-home")
    edit = record.receipt("en-US", "APP_IPHONE_61", "02-habit-edit")
    assert home is not None and edit is not None
    edit_path = result.run_directory / edit.file
    edit_path.write_bytes((result.run_directory / home.file).read_bytes())
    record.record(type(edit)(**{**edit.__dict__, "sha256": home.sha256, "simulator": "Media Max"}))
    save_run(result.run_directory, record)

    issues = validate_run(harness.profile(), result.run_directory)

    assert "en-US/APP_IPHONE_61/02-habit-edit: same image as 01-home" in issues
    assert any("captured on several simulators" in issue for issue in issues)


def test_fake_simctl_default_is_a_dedicated_media_device():
    assert FakeSimctl().devices[RUNTIME][0]["name"].startswith("Media ")


def test_resume_refuses_a_rebuild_that_changed_only_dart_code(tmp_path: Path):
    harness = Harness(tmp_path)
    kernel = (
        harness.profile().app_bundle / "Frameworks/App.framework/flutter_assets/kernel_blob.bin"
    )
    kernel.parent.mkdir(parents=True)
    kernel.write_bytes(b"dart v1")
    harness.hidden = {"Heute"}
    first = harness.batch().capture(harness.out)
    kernel.write_bytes(b"dart v2")  # Flutter debug rebuild: Runner stub unchanged

    with pytest.raises(LiveError, match="app was rebuilt"):
        harness.batch().capture(harness.out, resume_run_id=first.record.run_id)


def test_failed_status_bar_override_puts_the_appearance_back(tmp_path: Path):
    harness = Harness(tmp_path)
    harness.simctl.handlers["status_bar"] = lambda _call: (1, "", "status bar unavailable")

    result = harness.batch().capture(harness.out)

    assert "status bar" in result.record.failures[0]
    assert harness.calls("ui")[-2] == ["ui", PRO_UDID, "appearance", "dark"]
    assert harness.calls("ui")[-1] == ["ui", PRO_UDID, "content_size", "large"]


def test_failure_lines_shorten_app_and_profile_paths_outside_home(tmp_path: Path):
    harness = Harness(tmp_path)
    profile = harness.profile()
    error = RuntimeError(f"install failed: NSFilePath={profile.app_bundle} ({profile.source})")

    line = failure("x", error, tmp_path / "run", profile)

    assert str(tmp_path) not in line and "<app>" in line and "<profile>" in line


def test_failure_lines_shorten_resolved_and_unresolved_forms(tmp_path: Path):
    link = tmp_path / "link"
    real = tmp_path / "real"
    real.mkdir()
    link.symlink_to(real)
    error = RuntimeError(f"cannot write {real}/a.png or {link}/b.png")

    line = failure("x", error, link)

    assert line == "x: cannot write <run>/a.png or <run>/b.png"
