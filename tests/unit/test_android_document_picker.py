"""Tests for the isolated Android document-picker workflow."""

import hashlib

import pytest

from screenshot_tool.android_document_picker import (
    fixture_directory,
    result_matches_visible_text,
    run_document_picker,
)
from screenshot_tool.live_config import LiveSettings, LiveTarget


def test_fixture_directory_is_unique_and_contained_in_downloads():
    first = fixture_directory("a" * 32)
    second = fixture_directory("b" * 32)

    assert first == "/sdcard/Download/screenshot-tool-visual-a" + "a" * 31
    assert second.startswith("/sdcard/Download/screenshot-tool-visual-")
    assert first != second


@pytest.mark.parametrize("run_id", ["../escape", "bad/id", "short"])
def test_fixture_directory_rejects_non_hex_run_id(run_id: str):
    with pytest.raises(ValueError, match="run id"):
        fixture_directory(run_id)


def test_result_match_uses_exact_fixture_content_hash():
    content = "document-picker-fixture:sample-value"
    expected = "DOCUMENT_READ_OK:" + hashlib.sha256(content.encode()).hexdigest()

    assert result_matches_visible_text([expected], content)
    assert not result_matches_visible_text([expected + "x"], content)
    assert not result_matches_visible_text(["DOCUMENT_READ_FAILED"], content)


def test_workflow_rejects_non_emulator_config_before_starting_any_process(tmp_path):
    settings = LiveSettings(target=LiveTarget.WINDOWS, port=8765)

    with pytest.raises(ValueError, match="android_emulator"):
        run_document_picker(
            settings,
            "de.example.target",
            "Example App",
            tmp_path,
            emulator_factory=lambda **_kwargs: pytest.fail("must validate before emulator start"),
        )
