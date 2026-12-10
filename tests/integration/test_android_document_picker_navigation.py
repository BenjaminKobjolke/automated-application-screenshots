"""Navigation and fail-closed coverage for the Android picker workflow."""

from pathlib import Path
from unittest.mock import call

import pytest

from screenshot_tool.live_input import TextMatch
from screenshot_tool.live_types import LiveError
from tests.integration.android_picker_hierarchy_fixtures import (
    downloads_fixture_hierarchy as _downloads_fixture_hierarchy,
)
from tests.integration.android_picker_hierarchy_fixtures import (
    downloads_headings_hierarchy as _downloads_headings_hierarchy,
)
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


def test_picker_rejects_non_actionable_download_headings_in_provider_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from screenshot_tool import android_picker_flow

    monkeypatch.setattr(android_picker_flow, "_PROVIDER_ROOT_TIMEOUT_SECONDS", 0.01)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, provider_root_hierarchy_xml=_downloads_headings_hierarchy()
    )

    with pytest.raises(LiveError, match=r'No "Example App" entry showed Download'):
        _run_picker(tmp_path, runner, emulator)

    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels == ["Show roots", "Example App"]
    _assert_cleanup(runner, emulator)


def test_duplicate_provider_label_tries_entries_until_download_and_captures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from screenshot_tool import android_picker_flow

    monkeypatch.setattr(android_picker_flow, "_PROVIDER_ROOT_TIMEOUT_SECONDS", 0.01)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner,
        provider_count=2,
        failed_provider_indices=(0,),
        download_hierarchy_xml=_downloads_fixture_hierarchy(),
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
    assert labels[5].startswith("screenshot-tool-visual-")
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)


def test_picker_reports_indistinguishable_download_headings_without_tapping(
    tmp_path: Path,
):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, download_hierarchy_xml=_downloads_headings_hierarchy()
    )

    with pytest.raises(LiveError) as error:
        _run_picker(tmp_path, runner, emulator)

    message = str(error.value)
    assert "did not show one actionable exact fixture folder row" in message
    assert "Candidates: none" in message
    assert "Visible labels: Downloads" in message
    selected_folder_labels = [
        tap.args[0]
        for tap in screen.tap_text.call_args_list
        if tap.args[0] in {"Download", "Downloads"}
    ]
    assert selected_folder_labels == ["Download"]
    _assert_cleanup(runner, emulator)


@pytest.mark.parametrize("case", ["duplicate", "non_actionable"])
def test_picker_rejects_unsafe_fixture_folder_matches_and_cleans_up(
    tmp_path: Path,
    case: str,
):
    hierarchy = _downloads_fixture_hierarchy()
    row_start = hierarchy.index("      <!-- FIXTURE_ROW_START -->")
    row_end = hierarchy.index("      <!-- FIXTURE_ROW_END -->") + len(
        "      <!-- FIXTURE_ROW_END -->\n"
    )
    folder_row = hierarchy[row_start:row_end]
    if case == "duplicate":
        hierarchy = hierarchy.replace(folder_row, folder_row + folder_row)
    else:
        hierarchy = hierarchy.replace(
            'resource-id="fixture_row" clickable="true"',
            'resource-id="fixture_row" clickable="false"',
        )

    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, download_hierarchy_xml=hierarchy
    )

    with pytest.raises(LiveError, match="fixture folder"):
        _run_picker(tmp_path, runner, emulator)

    selected_folder_labels = [
        tap.args[0]
        for tap in screen.tap_text.call_args_list
        if tap.args[0].startswith("screenshot-tool-visual-")
    ]
    assert selected_folder_labels == []
    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels[:3] == ["Show roots", "Example App", "Download"]
    _assert_cleanup(runner, emulator)


def test_picker_taps_drawer_provider_row_not_app_chip_behind_drawer(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner,
        download_hierarchy_xml=_downloads_fixture_hierarchy(),
        covered_provider_chip=True,
    )

    _picker_image, result_image = _run_picker(tmp_path, runner, emulator)

    assert result_image.read_bytes().startswith(b"\x89PNG")
    provider_taps = [
        call_item
        for call_item in screen.tap_text.call_args_list
        if call_item.args[0] == "Example App"
    ]
    assert provider_taps == [call("Example App", TextMatch.CONTAINS, index=1)]
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)


def test_closing_roots_drawer_downloads_row_is_not_taken_for_provider_download(
    tmp_path: Path,
):
    shared_storage = (
        Path(__file__).parent.parent
        / "fixtures"
        / "android_picker_shared_storage_hierarchy.xml"
    ).read_text(encoding="utf-8")
    closing_drawer = """    <node class="android.widget.ListView"
          resource-id="com.google.android.documentsui:id/roots_list" clickable="false"
          bounds="[0,268][735,2361]">
      <node class="android.widget.LinearLayout" clickable="true" bounds="[0,583][735,730]">
        <node class="android.widget.TextView" text="Downloads" content-desc=""
              clickable="false" bounds="[168,631][714,682]" />
      </node>
    </node>
  </node>
</hierarchy>"""
    provider_root = shared_storage.replace("  </node>\n</hierarchy>", closing_drawer)
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner,
        download_hierarchy_xml=_downloads_fixture_hierarchy(),
        provider_root_hierarchy_xml=provider_root,
    )

    _run_picker(tmp_path, runner, emulator)

    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels[:3] == ["Show roots", "Example App", "Download"]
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
