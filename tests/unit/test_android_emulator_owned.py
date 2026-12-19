"""Tests for generation-scoped emulator claims."""

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from android_fakes import completed, env_with_sdk, fake_sdk

from screenshot_tool import (
    android_emulator_lifecycle,
    android_emulator_owned,
    android_emulator_runtime,
)
from screenshot_tool.android_emulator import AndroidEmulator
from screenshot_tool.emulator_claim import OwnedClaim
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity

_CAPTURE = "screenshot_tool.android_emulator_owned.ProcessIdentity.capture"


def _owned_emulator(
    tmp_path: Path, avd: str = "Pixel_9_Isolated"
) -> tuple[MagicMock, ReservationStore, AndroidEmulator]:
    """Build an emulator whose claim holds generation-a of the given AVD."""
    runner = MagicMock(spec=subprocess)
    store = ReservationStore(tmp_path / "reservations")
    assert store.acquire(avd, "caller-a", "generation-a", tmp_path / "session") is not None
    emulator = AndroidEmulator(
        runner=runner,
        environ=env_with_sdk(fake_sdk(tmp_path / "sdk")),
        claim=OwnedClaim(store, "generation-a", avd),
    )
    return runner, store, emulator


def _record_emulator(
    store: ReservationStore, monkeypatch: pytest.MonkeyPatch, *, alive: bool
) -> None:
    """Record emulator-5556 for generation-a with a process that is or is not still alive."""
    identity = ProcessIdentity(12345, 1.0, "Pixel_9_Isolated")
    assert store.update("Pixel_9_Isolated", "generation-a", emulator=identity, serial="emulator-5556")
    monkeypatch.setattr(ProcessIdentity, "is_alive_match", lambda _self: alive)


def _avd_by_serial(serial: str) -> str:
    return "Pixel_9_Demos" if serial == "emulator-5554" else "Pixel_9_Isolated"


def _fake_capture(pid: int, marker: str) -> ProcessIdentity:
    return ProcessIdentity(pid=pid, create_time=1.0, marker=marker)


@pytest.mark.parametrize("state", ["device", "offline", "unauthorized", "booting"])
def test_owned_ensure_refuses_any_existing_target_avd_without_mutating_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
):
    runner, _store, emulator = _owned_emulator(tmp_path, "Pixel_9_Demos")
    runner.run.side_effect = [
        completed(f"List of devices attached\nemulator-5554\t{state}\n"),
        completed("Pixel_9_Demos\n"),
    ]
    package_check = MagicMock(side_effect=AssertionError("must not inspect foreign emulator"))
    restart = MagicMock(side_effect=AssertionError("must not restart foreign emulator"))
    monkeypatch.setattr(android_emulator_owned, "package_manager_seconds", package_check)
    monkeypatch.setattr(android_emulator_lifecycle, "restart_degraded", restart)

    with pytest.raises((LiveError, RuntimeError), match="occupied"):
        emulator.ensure("Pixel_9_Demos", headless=True, timeout=1)

    package_check.assert_not_called()
    restart.assert_not_called()
    runner.Popen.assert_not_called()
    assert not any(
        call.args[0][-2:] == ["emu", "kill"] or "settings" in call.args[0]
        for call in runner.run.call_args_list
    )


def test_owned_ensure_refuses_when_target_avd_name_cannot_be_read(tmp_path: Path):
    runner, _store, emulator = _owned_emulator(tmp_path, "Pixel_9_Demos")
    runner.run.side_effect = [
        completed("List of devices attached\nemulator-5554\toffline\n"),
        completed("\n"),
    ]

    with pytest.raises((LiveError, RuntimeError), match="unreadable"):
        emulator.ensure("Pixel_9_Demos", headless=True, timeout=1)

    runner.Popen.assert_not_called()


def test_owned_ensure_does_not_use_package_manager_on_another_avd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    runner, store, emulator = _owned_emulator(tmp_path)
    monkeypatch.setattr(emulator, "device_states", lambda _timeout=None: {"emulator-5554": "device"})
    monkeypatch.setattr(emulator, "avd_name", _avd_by_serial)
    monkeypatch.setattr(emulator, "_wait_for_serial", lambda *_args, **_kwargs: "emulator-5556")
    monkeypatch.setattr(emulator, "_wait_for_boot", lambda *_args: None)
    monkeypatch.setattr(emulator, "_keep_awake", lambda _serial: None)
    monkeypatch.setattr(android_emulator_owned, "port_is_available", lambda _port: True)
    runner.run.side_effect = [
        completed("List of devices attached\nemulator-5554\tdevice\n"),
        completed("List of devices attached\nemulator-5554\tdevice\nemulator-5556\tdevice\n"),
    ]
    process = MagicMock(spec=subprocess.Popen)
    process.pid = 999999
    process.poll.return_value = None
    runner.Popen.return_value = process
    monkeypatch.setattr(_CAPTURE, _fake_capture)

    assert emulator.ensure("Pixel_9_Isolated", headless=True, timeout=1) == "emulator-5556"

    assert runner.Popen.call_count == 1
    assert runner.Popen.call_args.args[0][1:5] == ["-avd", "Pixel_9_Isolated", "-port", "5556"]
    assert runner.Popen.call_args.kwargs["env"] == emulator._launch_environment
    assert runner.Popen.call_args.kwargs["cwd"]
    assert store.held_avd("Pixel_9_Isolated").serial == "emulator-5556"


def test_owned_launch_uses_cleaned_explicit_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sdk = fake_sdk(tmp_path / "sdk")
    bundle = tmp_path / "fman"
    (bundle / "_internal").mkdir(parents=True)
    (bundle / "fman.exe").touch()
    runner, _store, emulator = _owned_emulator(tmp_path)
    emulator = AndroidEmulator(
        runner=runner,
        environ={"PATH": str(bundle), "ANDROID_HOME": str(sdk), "CUSTOM_SETTING": "keep"},
        claim=emulator.claim,
    )
    monkeypatch.setattr(emulator, "device_states", lambda _timeout=None: {})
    monkeypatch.setattr(emulator, "_wait_for_serial", lambda *_args, **_kwargs: "emulator-5556")
    monkeypatch.setattr(emulator, "avd_name", lambda _serial: "Pixel_9_Isolated")
    monkeypatch.setattr(emulator, "_wait_for_boot", lambda *_args: None)
    monkeypatch.setattr(emulator, "_keep_awake", lambda _serial: None)
    monkeypatch.setattr(android_emulator_owned, "port_is_available", lambda _port: True)
    runner.run.return_value = completed("List of devices attached\n")
    process = MagicMock(spec=subprocess.Popen)
    process.pid = 999999
    process.poll.return_value = None
    runner.Popen.return_value = process
    monkeypatch.setattr(_CAPTURE, _fake_capture)

    emulator.ensure("Pixel_9_Isolated", headless=True, timeout=1)

    child_environment = runner.Popen.call_args.kwargs["env"]
    assert str(bundle) not in child_environment.get("PATH", "")
    assert child_environment["CUSTOM_SETTING"] == "keep"
    assert child_environment["ANDROID_HOME"] == str(sdk)


def test_emulator_launched_into_fenced_generation_is_killed_through_its_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    runner, store, emulator = _owned_emulator(tmp_path)
    monkeypatch.setattr(emulator, "device_states", lambda _timeout=None: {})
    process = MagicMock(spec=subprocess.Popen)
    process.pid = 999999

    def launch_while_cleanup_fences(*_args, **_kwargs):
        assert store.update("Pixel_9_Isolated", "generation-a", state=ReservationState.STOPPING)
        return process

    runner.Popen.side_effect = launch_while_cleanup_fences
    monkeypatch.setattr(_CAPTURE, _fake_capture)
    kill_tree = MagicMock()
    monkeypatch.setattr(android_emulator_runtime, "kill_process_tree", kill_tree)

    with pytest.raises(LiveError, match="generation fenced"):
        emulator.ensure("Pixel_9_Isolated", headless=True, timeout=1)

    kill_tree.assert_called_once_with(999999)
    assert store.held_avd("Pixel_9_Isolated").emulator is None


def test_owned_recovery_reuses_only_its_recorded_live_serial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    runner, store, emulator = _owned_emulator(tmp_path)
    _record_emulator(store, monkeypatch, alive=True)
    monkeypatch.setattr(
        emulator,
        "device_states",
        lambda _timeout=None: {"emulator-5554": "device", "emulator-5556": "device"},
    )
    monkeypatch.setattr(emulator, "avd_name", _avd_by_serial)
    monkeypatch.setattr(emulator, "_wait_for_boot", lambda *_args: None)
    monkeypatch.setattr(emulator, "_keep_awake", lambda _serial: None)
    monkeypatch.setattr(android_emulator_owned, "package_manager_seconds", lambda *_args: 0.1)

    assert emulator.ensure("Pixel_9_Isolated", headless=True, timeout=1) == "emulator-5556"

    runner.Popen.assert_not_called()


def test_fenced_owned_generation_launches_nothing(tmp_path: Path):
    runner, store, emulator = _owned_emulator(tmp_path)
    store.update("Pixel_9_Isolated", "generation-a", state=ReservationState.STOPPING)

    with pytest.raises(LiveError, match="generation fenced"):
        emulator.ensure("Pixel_9_Isolated", headless=True, timeout=1)

    runner.run.assert_not_called()
    runner.Popen.assert_not_called()


def test_owned_stop_checks_process_identity_and_avd_before_kill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    runner, store, emulator = _owned_emulator(tmp_path)
    _record_emulator(store, monkeypatch, alive=True)
    monkeypatch.setattr(emulator, "avd_name", lambda _serial: "Pixel_9_Demos")
    remove_reverse = MagicMock()
    monkeypatch.setattr(emulator, "_remove_reverse", remove_reverse)
    kill_tree = MagicMock()
    monkeypatch.setattr(android_emulator_runtime, "kill_process_tree", kill_tree)

    with pytest.raises(LiveError, match="no longer belongs"):
        emulator.stop()

    runner.run.assert_not_called()
    remove_reverse.assert_not_called()
    kill_tree.assert_not_called()


def test_owned_stop_skips_pid_that_no_longer_matches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    runner, store, emulator = _owned_emulator(tmp_path)
    _record_emulator(store, monkeypatch, alive=False)

    emulator.stop()

    runner.run.assert_not_called()
    runner.Popen.assert_not_called()
