"""Process-level Windows evidence for emulator launch isolation."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from android_fake_helpers import install_fake_android
from live_recovery_helpers import owned_error_session, recover, request_file

from screenshot_tool.live_ownership import OWNER_ENV, RESERVATION_DIR_ENV
from screenshot_tool.live_reservations import ReservationState, ReservationStore

PROBE = Path(__file__).parents[1] / "fixtures" / "windows_dll_inheritance_probe.py"


def _contaminated_bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / "synthetic fman bundle"
    (bundle / "_internal").mkdir(parents=True)
    (bundle / "fman.exe").touch()
    return bundle


def _assert_clean_launch_path(state: Path, bundle: Path, sdk_bin: Path) -> None:
    launch_path = next(
        line.removeprefix("launch-path ")
        for line in (state / "calls.log").read_text(encoding="utf-8").splitlines()
        if line.startswith("launch-path ")
    )
    assert str(bundle).casefold() not in launch_path.casefold()
    assert str(sdk_bin).casefold() in launch_path.casefold()


def test_recovery_cold_boot_cleans_fman_path_and_keeps_fake_sdk(tmp_path, monkeypatch, request):
    state = install_fake_android(tmp_path, monkeypatch, request)
    bundle = _contaminated_bundle(tmp_path)
    sdk_bin = tmp_path / "sdk-bin"
    monkeypatch.setenv("PATH", str(bundle / "_internal") + os.pathsep + str(sdk_bin) + os.pathsep + os.environ["PATH"])
    reservations = ReservationStore(tmp_path / "reservations")
    monkeypatch.setenv(OWNER_ENV, "recovery-test-owner")
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_GENERATION", "recovery-generation-a")
    monkeypatch.setenv(RESERVATION_DIR_ENV, str(reservations.directory))
    folder, _ = owned_error_session(tmp_path, monkeypatch)
    result = recover(folder, request_file(tmp_path, package="com.example.validation"))

    assert result.returncode == 0, result.stdout + result.stderr
    _assert_clean_launch_path(state, bundle, sdk_bin)


@pytest.mark.skipif(os.name != "nt", reason="Windows DLL directory inheritance only")
def test_child_probe_sees_clean_dll_directory_and_parent_is_restored(tmp_path):
    bundle = tmp_path / "synthetic fman bundle"
    (bundle / "_internal").mkdir(parents=True)
    (bundle / "fman.exe").touch()
    dll_directory = bundle / "_internal"
    output = tmp_path / "probe.json"
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    set_directory = kernel32.SetDllDirectoryW
    set_directory.argtypes = [ctypes.c_wchar_p]
    set_directory.restype = ctypes.c_int
    original = ""
    get_directory = kernel32.GetDllDirectoryW
    get_directory.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_wchar)]
    get_directory.restype = ctypes.c_uint32
    size = get_directory(0, None)
    if size:
        buffer = ctypes.create_unicode_buffer(size + 1)
        get_directory(len(buffer), buffer)
        original = buffer.value

    try:
        assert set_directory(str(dll_directory))
        baseline_path = tmp_path / "baseline.json"
        baseline = subprocess.run(
            [sys.executable, str(PROBE), "leaf", str(baseline_path)],
            check=True,
            timeout=15,
            capture_output=True,
            text=True,
        )
        assert baseline.returncode == 0
        assert json.loads(baseline_path.read_text(encoding="utf-8"))["dll_directory"] == str(dll_directory)

        intermediary = subprocess.run(
            [sys.executable, str(PROBE), "intermediate", str(output)],
            check=True,
            timeout=30,
            capture_output=True,
            text=True,
        )
        assert intermediary.returncode == 0
        intermediate_result = json.loads(output.read_text(encoding="utf-8"))
        assert intermediate_result["dll_directory"] == str(dll_directory)
        assert intermediate_result["grandchild_exit"] == 0
        grandchild = json.loads(output.with_name("grandchild.json").read_text(encoding="utf-8"))
        assert grandchild["dll_directory"] == ""
        current_size = get_directory(0, None)
        current = ""
        if current_size:
            current_buffer = ctypes.create_unicode_buffer(current_size + 1)
            get_directory(len(current_buffer), current_buffer)
            current = current_buffer.value
        assert current == str(dll_directory)
    finally:
        assert set_directory(original or None)
