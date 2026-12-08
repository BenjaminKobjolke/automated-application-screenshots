"""Capture Android system document-picker flows with a disposable fixture."""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

from screenshot_tool import android_emulator_runtime
from screenshot_tool.android_emulator import AndroidEmulator
from screenshot_tool.app_logger import AppLogger
from screenshot_tool.config import load_config
from screenshot_tool.device_screen import DeviceScreen
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_input import TextMatch
from screenshot_tool.live_types import LiveError

_PACKAGE_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
_RUN_ID_PATTERN = re.compile(r"[0-9a-f]{32}")
_CALLER_PACKAGE = "de.xida.screenshottests.documentpicker"
_CALLER_ACTIVITY = f"{_CALLER_PACKAGE}/de.xida.screenshottests.DocumentPickerActivity"
_FIXTURE_FILENAME = "sample.txt"
_FIXTURE_PREFIX = "document-picker-fixture:"
_RESULT_PREFIX = "DOCUMENT_READ_OK:"
_RESULT_TIMEOUT_SECONDS = 30


class CommandRunner(Protocol):
    """Subprocess interface shared by the workflow and emulator driver."""

    def run(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]: ...

    def Popen(self, args: list[str], **kwargs: Any) -> subprocess.Popen[str]: ...


def fixture_directory(run_id: str) -> str:
    """Return the disposable Downloads directory for a validated UUID hex token."""
    if not _RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError("run id must be exactly 32 lowercase hexadecimal characters")
    return f"/sdcard/Download/screenshot-tool-visual-{run_id}"


def _result_label(expected_text: str) -> str:
    """Create the accessible success label expected from the caller app."""
    digest = hashlib.sha256(expected_text.encode("utf-8")).hexdigest()
    return f"{_RESULT_PREFIX}{digest}"


def result_matches_visible_text(visible_text: Sequence[str], expected_text: str) -> bool:
    """Confirm the caller exposed the exact fixture-content digest accessibly."""
    return _result_label(expected_text) in visible_text


def _run_adb(
    runner: CommandRunner, adb: str, serial: str, *arguments: str
) -> subprocess.CompletedProcess[Any]:
    try:
        return android_emulator_runtime.run_adb(
            runner,
            [adb, "-s", serial, *arguments],
            capture_output=True,
            check=True,
            text=True,
        )
    except subprocess.CalledProcessError as error:
        stderr = error.stderr
        detail = stderr.decode(errors="replace") if isinstance(stderr, bytes) else str(stderr)
        message = detail.strip() or str(error)
        raise LiveError(f"Android document-picker command failed: {message}") from error


def _validate_request(target_package: str, provider_label: str, live: LiveSettings | None) -> None:
    if live is None or live.target is not LiveTarget.ANDROID_EMULATOR:
        raise ValueError("live.target must be configured as android_emulator")
    if not live.avd:
        raise ValueError("live.avd must name the Android emulator AVD")
    if not _PACKAGE_PATTERN.fullmatch(target_package):
        raise ValueError("target package must be a fully qualified Android package name")
    if not provider_label.strip():
        raise ValueError("provider label must not be empty")


def _build_caller(runner: CommandRunner, app_root: Path, apk: Path) -> None:
    gradle_command = ["gradle"]
    if sys.platform == "win32":
        gradle_command = ["cmd", "/c", *gradle_command]
    runner.run(
        gradle_command
        + [
            "-p",
            str(app_root),
            "assembleDebug",
            "assembleAndroidTest",
            "--no-daemon",
        ],
        cwd=str(Path(__file__).parent.parent),
        capture_output=True,
        check=True,
        text=True,
        timeout=300,
    )
    if not apk.is_file():
        raise LiveError(f"Android caller build did not produce {apk}")
    AppLogger.info("Android document-picker caller build completed")


def _wait_for_visible_text(
    screen: DeviceScreen,
    success_predicate: Callable[[list[str]], bool],
    timeout_message: Callable[[list[str]], str],
) -> list[str]:
    deadline = time.monotonic() + _RESULT_TIMEOUT_SECONDS
    last_visible: list[str] = []
    while time.monotonic() < deadline:
        last_visible = screen.visible_text()
        if success_predicate(last_visible):
            return last_visible
        time.sleep(0.5)
    raise LiveError(timeout_message(last_visible))


def _wait_for_result(screen: DeviceScreen) -> list[str]:
    return _wait_for_visible_text(
        screen,
        lambda visible: _RESULT_PREFIX in " ".join(visible)
        or "DOCUMENT_READ_FAILED" in " ".join(visible),
        lambda visible: (
            "Caller did not report the selected document result within 30 seconds; "
            f"visible labels: {', '.join(visible[:12]) or 'none'}"
        ),
    )


def _wait_for_label(screen: DeviceScreen, expected: str) -> None:
    """Wait until one visible UI label contains the requested text."""
    _wait_for_visible_text(
        screen,
        lambda visible: any(expected in label for label in visible),
        lambda _visible: f'Android picker did not show "{expected}" within 30 seconds',
    )


def _capture_picker_flow(
    screen: DeviceScreen, provider_label: str, remote_directory: str
) -> tuple[bytes, bytes, list[str]]:
    _wait_for_label(screen, "Show roots")
    picker_image = screen.capture_png()
    screen.tap_text("Show roots", TextMatch.CONTAINS)
    _wait_for_label(screen, provider_label)
    screen.tap_text(provider_label, TextMatch.CONTAINS)
    _wait_for_label(screen, "Download")
    screen.tap_text("Download", TextMatch.EXACT)
    folder_name = remote_directory.rsplit("/", 1)[-1]
    _wait_for_label(screen, folder_name)
    screen.tap_text(folder_name, TextMatch.EXACT)
    _wait_for_label(screen, _FIXTURE_FILENAME)
    screen.tap_text(_FIXTURE_FILENAME, TextMatch.EXACT)
    visible = _wait_for_result(screen)
    return picker_image, screen.capture_png(), visible


def run_document_picker(
    live: LiveSettings | None,
    target_package: str,
    provider_label: str,
    output_dir: str | Path,
    *,
    runner: CommandRunner = subprocess,
    emulator_factory: type[AndroidEmulator] = AndroidEmulator,
) -> tuple[Path, Path]:
    """Build the caller, capture the picker flow, verify URI reading, and clean up."""
    _validate_request(target_package, provider_label, live)
    assert live is not None
    app_root = Path(__file__).parent.parent / "test_apps" / "android_document_picker"
    apk = app_root / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    picker_image = output / "picker.png"
    result_image = output / "caller-result.png"
    emulator = emulator_factory(runner=runner)
    serial: str | None = None
    remote_directory: str | None = None
    fixture_created = False
    try:
        _build_caller(runner, app_root, apk)

        serial = emulator.ensure(
            live.avd,
            headless=live.headless,
            timeout=float(live.start_timeout),
            gpu=live.gpu,
        )
        if not serial.startswith("emulator-"):
            raise LiveError("Android document-picker workflow requires an emulator target")
        adb = emulator.adb_path()
        installed = _run_adb(runner, adb, serial, "shell", "pm", "path", target_package)
        if not installed.stdout.strip().startswith("package:"):
            raise LiveError(f"Target app {target_package} must already be installed on {live.avd}")

        run_id = uuid.uuid4().hex
        remote_directory = fixture_directory(run_id)
        expected_text = f"{_FIXTURE_PREFIX}{run_id}"
        with tempfile.TemporaryDirectory(prefix="android-document-picker-") as temp_dir:
            fixture = Path(temp_dir) / _FIXTURE_FILENAME
            fixture.write_text(expected_text, encoding="utf-8")
            _run_adb(runner, adb, serial, "shell", "mkdir", "-p", remote_directory)
            fixture_created = True
            _run_adb(
                runner,
                adb,
                serial,
                "push",
                str(fixture),
                f"{remote_directory}/{_FIXTURE_FILENAME}",
            )
            _run_adb(runner, adb, serial, "install", "-r", str(apk))
            _run_adb(
                runner,
                adb,
                serial,
                "shell",
                "am",
                "start",
                "-n",
                _CALLER_ACTIVITY,
                "--es",
                "expected_text",
                expected_text,
            )

        screen = emulator.device_screen()
        picker_png, result_png, visible = _capture_picker_flow(
            screen, provider_label, remote_directory
        )
        picker_image.write_bytes(picker_png)
        result_image.write_bytes(result_png)
        if not result_matches_visible_text(visible, expected_text):
            raise LiveError(
                "The caller opened a document but its accessible result did not match "
                "the fixture content"
            )
        return picker_image, result_image
    finally:
        try:
            fixture_can_be_removed = (
                fixture_created and serial is not None and remote_directory is not None
            )
            if fixture_can_be_removed:
                assert serial is not None
                assert remote_directory is not None
                _run_adb(
                    runner,
                    emulator.adb_path(),
                    serial,
                    "shell",
                    "rm",
                    "-rf",
                    remote_directory,
                )
        finally:
            emulator.stop()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the document-picker capture command-line workflow."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="Screenshot-tool project JSON config")
    parser.add_argument("--target-package", required=True, help="Installed app package under test")
    parser.add_argument("--provider-label", required=True, help="Name shown in Android's picker")
    parser.add_argument("--output-dir", required=True, help="Folder for the two PNG screenshots")
    args = parser.parse_args(argv)
    try:
        settings = load_config(args.config)
        picker_image, result_image = run_document_picker(
            settings.live,
            args.target_package,
            args.provider_label,
            args.output_dir,
        )
    except (OSError, ValueError, LiveError, subprocess.CalledProcessError) as error:
        AppLogger.error(f"Android document-picker capture failed: {error}")
        return 1
    AppLogger.info(f"Saved picker screenshot: {picker_image}")
    AppLogger.info(f"Saved caller result screenshot: {result_image}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
