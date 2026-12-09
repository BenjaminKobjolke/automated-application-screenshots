"""Fake-ADB integration coverage for the Android picker workflow."""

import sys
from pathlib import Path
from unittest.mock import call

import pytest

from screenshot_tool.live_input import TextMatch
from screenshot_tool.live_types import LiveError
from tests.integration.android_picker_test_support import (
    FakeCommandRunner,
)
from tests.integration.android_picker_test_support import (
    assert_cleanup as _assert_cleanup,
)
from tests.integration.android_picker_test_support import (
    assert_document_read as _assert_document_read,
)
from tests.integration.android_picker_test_support import (
    run_picker as _run_picker,
)
from tests.integration.android_picker_test_support import (
    workflow_mocks as _workflow_mocks,
)


def test_fake_adb_workflow_builds_installs_captures_and_cleans_fixture(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner)
    output = tmp_path / "captures"

    picker_image, result_image = _run_picker(output, runner, emulator)

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    assert screen.capture_png.call_count == 2
    tapped_labels = [call.args[0] for call in screen.tap_text.call_args_list]
    assert tapped_labels[:3] == ["Show roots", "Example App", "Download"]
    assert tapped_labels[3].startswith("screenshot-tool-visual-")
    assert tapped_labels[4] == "sample.txt"
    build_command = next(
        command
        for command in runner.commands
        if command[0] == "gradle" or command[:3] == ["cmd", "/c", "gradle"]
    )
    prefix = ["cmd", "/c"] if sys.platform == "win32" else []
    assert build_command == [
        *prefix,
        "gradle",
        "-p",
        str(Path(__file__).parent.parent.parent / "test_apps" / "android_document_picker"),
        "assembleDebug",
        "assembleAndroidTest",
        "--no-daemon",
    ]
    _assert_cleanup(runner, emulator)


def test_failed_capture_still_cleans_own_fixture_and_stops_emulator(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner)
    screen.capture_png.side_effect = RuntimeError("capture failed")

    with pytest.raises(RuntimeError, match="capture failed"):
        _run_picker(tmp_path, runner, emulator)

    _assert_cleanup(runner, emulator)


def test_duplicate_provider_label_tries_entries_until_download_and_captures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from screenshot_tool import android_picker_flow

    monkeypatch.setattr(android_picker_flow, "_PROVIDER_ROOT_TIMEOUT_SECONDS", 0.01)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, provider_count=2, failed_provider_indices=(0,)
    )
    output = tmp_path / "captures"

    picker_image, result_image = _run_picker(output, runner, emulator)

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    assert screen.capture_png.call_count == 2
    provider_taps = [
        call_item
        for call_item in screen.tap_text.call_args_list
        if call_item.args[0] == "Example App"
    ]
    assert provider_taps == [
        call("Example App", TextMatch.CONTAINS, index=0),
        call("Example App", TextMatch.CONTAINS, index=1),
    ]
    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels[:5] == [
        "Show roots",
        "Example App",
        "Show roots",
        "Example App",
        "Download",
    ]
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)


@pytest.mark.parametrize("download_label", ["Download", "Downloads"])
def test_picker_selects_exact_download_folder_label_and_captures(
    tmp_path: Path, download_label: str
):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner, download_labels=(download_label,))

    picker_image, result_image = _run_picker(tmp_path, runner, emulator)

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    assert screen.capture_png.call_count == 2
    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels[:3] == ["Show roots", "Example App", download_label]
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)


def test_picker_selects_actionable_downloads_when_context_repeats_label(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner,
        download_labels=("Downloads",),
        non_actionable_download_labels=("Downloads",),
    )

    picker_image, result_image = _run_picker(tmp_path, runner, emulator)

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels[:3] == ["Show roots", "Example App", "Downloads"]
    screen.tap_text.assert_any_call("Downloads", TextMatch.EXACT, index=1)
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)


def test_picker_reports_indistinguishable_download_headings_without_tapping(
    tmp_path: Path,
):
    fixture = (
        Path(__file__).parent.parent
        / "fixtures"
        / "android_picker_downloads_hierarchy.xml"
    )
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, download_hierarchy_xml=fixture.read_text(encoding="utf-8")
    )

    with pytest.raises(LiveError) as error:
        _run_picker(tmp_path, runner, emulator)

    message = str(error.value)
    assert "did not show an actionable exact Download or Downloads folder row" in message
    assert "index=0 actionable=false" in message
    assert "index=1 actionable=false" in message
    assert "com.google.android.documentsui:id/breadcrumb_text" in message
    assert "com.google.android.documentsui:id/toolbar" in message
    selected_folder_labels = [
        tap.args[0]
        for tap in screen.tap_text.call_args_list
        if tap.args[0] in {"Download", "Downloads"}
    ]
    assert selected_folder_labels == []
    _assert_cleanup(runner, emulator)


@pytest.mark.parametrize(
    ("download_labels", "error"),
    [
        ((), "Download or Downloads"),
        (("Download", "Downloads"), "ambiguous"),
        (("Downloads", "Downloads"), "ambiguous"),
    ],
)
def test_picker_rejects_missing_or_ambiguous_download_label_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    download_labels: tuple[str, ...],
    error: str,
):
    from screenshot_tool import android_picker_flow

    monkeypatch.setattr(android_picker_flow, "_PROVIDER_ROOT_TIMEOUT_SECONDS", 0.01)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner, download_labels=download_labels)

    with pytest.raises(LiveError, match=error):
        _run_picker(tmp_path, runner, emulator)

    selected_folder_labels = [
        tap.args[0]
        for tap in screen.tap_text.call_args_list
        if tap.args[0] in {"Download", "Downloads"}
    ]
    assert selected_folder_labels == []
    _assert_cleanup(runner, emulator)


def test_provider_entries_without_download_report_failure_and_clean_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from screenshot_tool import android_picker_flow

    monkeypatch.setattr(android_picker_flow, "_PROVIDER_ROOT_TIMEOUT_SECONDS", 0.01)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, provider_count=2, failed_provider_indices=(0, 1)
    )

    with pytest.raises(LiveError, match=r"Example App.*2 entries"):
        _run_picker(tmp_path, runner, emulator)

    provider_taps = [
        call_item
        for call_item in screen.tap_text.call_args_list
        if call_item.args[0] == "Example App"
    ]
    assert provider_taps == [
        call("Example App", TextMatch.CONTAINS, index=0),
        call("Example App", TextMatch.CONTAINS, index=1),
    ]
    _assert_cleanup(runner, emulator)
