"""Exporting a validated run as the updater's media folder, and the review gallery."""

import json
from pathlib import Path

import pytest
from ios_media_helpers import Harness

from screenshot_tool.ios_media_export import ExportError, export_run
from screenshot_tool.ios_media_review import write_review
from screenshot_tool.ios_media_validate import validate_run


@pytest.fixture
def captured(tmp_path: Path):
    harness = Harness(tmp_path)
    result = harness.batch().capture(harness.out)
    return harness, result.run_directory


def test_export_writes_the_contract_sets_file_and_files(captured, tmp_path: Path):
    harness, run = captured

    result = export_run(harness.profile(), run, tmp_path / "export")

    assert result.sets_file == tmp_path / "export" / "media" / "1.0.0" / "sets.json"
    sets = json.loads(result.sets_file.read_text())
    assert sets["schema"] == 1 and sets["lookupVersion"] == "2026-12-18"
    assert sets["version"] == "1.0.0"
    assert sets["sets"][0] == {
        "locale": "en-US",
        "displayType": "APP_IPHONE_61",
        "operation": "replace",
        "files": [
            "en-US/APP_IPHONE_61/01-home.png",
            "en-US/APP_IPHONE_61/02-habit-edit.png",
        ],
    }
    for entry in sets["sets"]:
        for file in entry["files"]:
            assert (result.sets_file.parent / file).is_file()
    receipt = json.loads((run / "export.json").read_text())
    assert "sets.json" in receipt["files"] and str(tmp_path) not in json.dumps(receipt)


def test_existing_export_is_refused_then_kept_aside_on_replace(captured, tmp_path: Path):
    harness, run = captured
    export_run(harness.profile(), run, tmp_path / "export")

    with pytest.raises(ExportError, match="pass --replace"):
        export_run(harness.profile(), run, tmp_path / "export")
    result = export_run(harness.profile(), run, tmp_path / "export", replace=True)

    assert result.replaced is not None and (result.replaced / "sets.json").is_file()
    assert result.sets_file.is_file()
    assert not list((tmp_path / "export" / "media").glob(".*staging"))


def test_changed_capture_blocks_export(captured, tmp_path: Path):
    harness, run = captured
    (run / "captures" / "de-DE" / "APP_IPHONE_61" / "01-home.png").write_bytes(b"edited")

    assert "de-DE/APP_IPHONE_61/01-home: file changed since capture" in validate_run(
        harness.profile(), run
    )
    with pytest.raises(ExportError, match="not exportable"):
        export_run(harness.profile(), run, tmp_path / "export")
    assert not (tmp_path / "export" / "media" / "1.0.0").exists()


def test_stray_files_in_captures_are_reported(captured):
    harness, run = captured
    (run / "captures" / "en-US" / "APP_IPHONE_61" / "03-extra.png").write_bytes(b"x")

    assert "unexpected file captures/en-US/APP_IPHONE_61/03-extra.png" in validate_run(
        harness.profile(), run
    )


def test_review_gallery_lists_every_capture_and_records_no_approval(captured):
    harness, run = captured

    page = write_review(harness.profile(), run).read_text()

    assert page.count("<img ") == 4
    assert "captures/de-DE/APP_IPHONE_61/02-habit-edit.png" in page
    assert "not recorded by the tool" in page
    assert "no problems found" in page
