"""Fake-ADB integration coverage for the Android picker workflow."""

import sys
from pathlib import Path

import pytest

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


def test_fake_adb_workflow_builds_installs_captures_and_cleans_fixture(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, download_hierarchy_xml=_downloads_fixture_hierarchy()
    )
    output = tmp_path / "captures"

    picker_image, result_image = _run_picker(output, runner, emulator)

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    assert screen.capture_png.call_count == 2
    tapped_labels = [call.args[0] for call in screen.tap_text.call_args_list]
    assert tapped_labels[0:3] == ["Show roots", "Example App", "Download"]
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
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)


def test_failed_capture_still_cleans_own_fixture_and_stops_emulator(tmp_path: Path):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(runner)
    screen.capture_png.side_effect = RuntimeError("capture failed")

    with pytest.raises(RuntimeError, match="capture failed"):
        _run_picker(tmp_path, runner, emulator)

    _assert_cleanup(runner, emulator)


def test_missing_fixture_file_records_picker_and_remote_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from screenshot_tool import android_document_picker, android_picker_flow

    original_wait = android_picker_flow._wait_for_visible_text

    def quick_wait(*args: object, **kwargs: object) -> list[str]:
        kwargs["timeout"] = 0.01
        return original_wait(*args, **kwargs)

    monkeypatch.setattr(android_picker_flow, "_wait_for_visible_text", quick_wait)
    logs: list[str] = []
    monkeypatch.setattr(android_document_picker.AppLogger, "info", logs.append)
    runner = FakeCommandRunner()
    emulator, _ = _workflow_mocks(
        runner,
        download_hierarchy_xml=_downloads_fixture_hierarchy(),
        fixture_listing=(),
    )
    output = tmp_path / "captures"

    with pytest.raises(LiveError, match=r'sample\.txt.*visible labels:'):
        _run_picker(output, runner, emulator)

    diagnostic_commands = [
        command
        for command in runner.commands
        if "ls" in command or ("cat" in command and command[-1].endswith("/sample.txt"))
    ]
    cleanup_index = next(
        index for index, command in enumerate(runner.commands) if "rm" in command
    )
    assert len(diagnostic_commands) == 2
    assert all(runner.commands.index(command) < cleanup_index for command in diagnostic_commands)
    assert (output / "picker-failure-hierarchy.xml").read_text(encoding="utf-8") == (
        "<hierarchy />"
    )
    assert any("remote fixture listing" in message.lower() for message in logs)
    assert any("sample.txt" in message and "matches expected" in message for message in logs)
    _assert_cleanup(runner, emulator)


def test_fixture_diagnostic_command_failure_preserves_picker_error_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from screenshot_tool import android_picker_flow

    original_wait = android_picker_flow._wait_for_visible_text

    def quick_wait(*args: object, **kwargs: object) -> list[str]:
        kwargs["timeout"] = 0.01
        return original_wait(*args, **kwargs)

    monkeypatch.setattr(android_picker_flow, "_wait_for_visible_text", quick_wait)
    runner = FakeCommandRunner(fail_fixture_diagnostics=True)
    emulator, _screen = _workflow_mocks(
        runner,
        download_hierarchy_xml=_downloads_fixture_hierarchy(),
        fixture_listing=(),
    )

    with pytest.raises(LiveError, match=r'sample\.txt.*visible labels:') as error:
        _run_picker(tmp_path, runner, emulator)

    assert "diagnostic failed" not in str(error.value)
    _assert_cleanup(runner, emulator)


def test_picker_opens_provider_download_and_selects_fixture_folder(
    tmp_path: Path,
):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner, download_hierarchy_xml=_downloads_fixture_hierarchy()
    )

    picker_image, result_image = _run_picker(tmp_path, runner, emulator)

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels[:3] == ["Show roots", "Example App", "Download"]
    assert labels[3].startswith("screenshot-tool-visual-")
    assert labels[4] == "sample.txt"
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)


@pytest.mark.parametrize("fixture_visible", [True, False])
def test_picker_ignores_initial_android_downloads_listing(
    tmp_path: Path, fixture_visible: bool
):
    runner = FakeCommandRunner()
    emulator, screen = _workflow_mocks(
        runner,
        download_hierarchy_xml=_downloads_fixture_hierarchy(),
        initial_downloads=True,
        initial_download_hierarchy_xml=None
        if fixture_visible
        else _downloads_headings_hierarchy(),
    )

    picker_image, result_image = _run_picker(tmp_path, runner, emulator)

    assert picker_image.read_bytes().startswith(b"\x89PNG")
    assert result_image.read_bytes().startswith(b"\x89PNG")
    assert screen.capture_png.call_count == 2
    labels = [tap.args[0] for tap in screen.tap_text.call_args_list]
    assert labels[:3] == ["Show roots", "Example App", "Download"]
    assert labels[3].startswith("screenshot-tool-visual-")
    assert labels[4] == "sample.txt"
    _assert_document_read(runner, screen)
    _assert_cleanup(runner, emulator)
