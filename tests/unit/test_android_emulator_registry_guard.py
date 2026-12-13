"""Tests for ordinary emulator flows respecting owned AVD reservations."""

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from android_fakes import completed, env_with_sdk, fake_sdk

from screenshot_tool import android_emulator_lifecycle
from screenshot_tool.android_document_picker import run_document_picker
from screenshot_tool.android_emulator import AndroidEmulator
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.live_types import LiveError


def _hold_avd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(directory))
    store = ReservationStore(directory)
    assert store.acquire("Pixel_9_Demos", "caller-a", "generation-a", tmp_path / "session")


def test_ordinary_ensure_refuses_held_avd_before_reuse_or_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _hold_avd(tmp_path, monkeypatch)
    sdk = fake_sdk(tmp_path / "sdk")
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [
        completed("List of devices attached\nemulator-5554\tdevice\n"),
        completed("Pixel_9_Demos\n"),
    ]
    emulator = AndroidEmulator(runner=runner, environ=env_with_sdk(sdk))

    with pytest.raises((LiveError, RuntimeError), match="reserved"):
        emulator.ensure("Pixel_9_Demos", headless=True, timeout=1)

    runner.Popen.assert_not_called()
    assert not any("pm" in call.args[0] or "kill" in call.args[0] for call in runner.run.call_args_list)


def test_document_picker_uses_registry_guard_before_device_side_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _hold_avd(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "screenshot_tool.android_document_picker._build_caller",
        lambda *_args: None,
    )
    sdk = fake_sdk(tmp_path / "sdk")
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [
        completed("List of devices attached\nemulator-5554\tdevice\n"),
        completed("Pixel_9_Demos\n"),
    ]
    settings = LiveSettings(target=LiveTarget.ANDROID_EMULATOR, avd="Pixel_9_Demos", port=8765)

    with pytest.raises((LiveError, RuntimeError), match="reserved"):
        run_document_picker(
            settings,
            "com.example.target",
            "Shared storage",
            tmp_path / "out",
            runner=runner,
            emulator_factory=lambda **kwargs: AndroidEmulator(
                environ=env_with_sdk(sdk), **kwargs
            ),
        )

    assert not any("pm" in call.args[0] for call in runner.run.call_args_list)


def test_ordinary_ensure_skips_reserved_first_serial_when_avd_is_unspecified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    directory = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(directory))
    store = ReservationStore(directory)
    store.acquire("Pixel_9_Demos", "caller-a", "generation-a", tmp_path / "session")
    sdk = fake_sdk(tmp_path / "sdk")
    runner = MagicMock(spec=subprocess)
    emulator = AndroidEmulator(runner=runner, environ=env_with_sdk(sdk))
    monkeypatch.setattr(
        emulator,
        "device_states",
        lambda _timeout=None: {"emulator-5554": "device", "emulator-5556": "device"},
    )
    monkeypatch.setattr(
        emulator,
        "avd_name",
        lambda serial: "Pixel_9_Demos" if serial == "emulator-5554" else "Pixel_9_Isolated",
    )
    monkeypatch.setattr(emulator, "_wait_for_boot", lambda *_args: None)
    monkeypatch.setattr(emulator, "_keep_awake", lambda _serial: None)
    runner.run.return_value = completed("0\n")

    assert emulator.ensure(None, headless=True, timeout=1) == "emulator-5556"

    runner.Popen.assert_not_called()


def test_ordinary_ensure_rechecks_reservation_before_degraded_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    directory = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(directory))
    store = ReservationStore(directory)
    sdk = fake_sdk(tmp_path / "sdk")
    runner = MagicMock(spec=subprocess)
    emulator = AndroidEmulator(runner=runner, environ=env_with_sdk(sdk))
    monkeypatch.setattr(
        emulator,
        "device_states",
        lambda _timeout=None: {"emulator-5554": "device"},
    )
    monkeypatch.setattr(emulator, "avd_name", lambda _serial: "Pixel_9_Demos")
    monkeypatch.setattr(emulator, "_wait_for_boot", lambda *_args: None)
    monkeypatch.setattr(
        android_emulator_lifecycle,
        "package_manager_seconds",
        lambda *_args: (
            store.acquire("Pixel_9_Demos", "caller-a", "generation-a", tmp_path / "session"),
            20.0,
        )[1],
    )
    restart = MagicMock(side_effect=AssertionError("reserved device must not restart"))
    monkeypatch.setattr(android_emulator_lifecycle, "restart_degraded", restart)

    with pytest.raises((LiveError, RuntimeError), match="reserved"):
        emulator.ensure("Pixel_9_Demos", headless=True, timeout=1)

    restart.assert_not_called()


def test_ordinary_ensure_rechecks_reservation_immediately_before_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    directory = tmp_path / "reservations"
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(directory))
    store = ReservationStore(directory)
    sdk = fake_sdk(tmp_path / "sdk")
    runner = MagicMock(spec=subprocess)
    emulator = AndroidEmulator(runner=runner, environ=env_with_sdk(sdk))
    monkeypatch.setattr(emulator, "device_states", lambda _timeout=None: {})

    def reserve_during_path_lookup() -> str:
        store.acquire("Pixel_9_Demos", "caller-a", "generation-a", tmp_path / "session")
        return str(sdk / "emulator" / "emulator.exe")

    monkeypatch.setattr(emulator, "_emulator_path", reserve_during_path_lookup)

    with pytest.raises((LiveError, RuntimeError), match="reserved"):
        emulator.ensure("Pixel_9_Demos", headless=True, timeout=1)

    runner.Popen.assert_not_called()
