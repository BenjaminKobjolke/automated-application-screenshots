"""Recovery device tests for a prior recovery record left by an earlier attempt."""

import subprocess
from unittest.mock import MagicMock

import psutil
import pytest
from android_fakes import completed

from screenshot_tool import live_recovery_device, live_recovery_prior
from screenshot_tool.android_emulator_owned import ProcessIdentity
from screenshot_tool.process_tree import ProcessObservation, ProcessObservationKind


def test_retry_reuses_prior_recovery_process_before_original_identity(
    monkeypatch: pytest.MonkeyPatch,
):
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [
        completed("List of devices attached\nemulator-5558\tdevice\n"),
        completed("Pixel_9_Isolated\n"),
    ]
    original = ProcessIdentity(101, 10.0, "Pixel_9_Isolated")
    recovered = ProcessIdentity(202, 20.0, "Pixel_9_Isolated")
    monkeypatch.setattr(
        live_recovery_device,
        "observe_process",
        lambda candidate: ProcessObservation(
            ProcessObservationKind.MATCHING,
            _process("5558") if candidate == recovered else None,
        ),
    )
    monkeypatch.setattr(
        live_recovery_prior,
        "observe_process",
        lambda candidate: ProcessObservation(
            ProcessObservationKind.MATCHING,
            _process("5558") if candidate == recovered else None,
        ),
    )
    monkeypatch.setattr(live_recovery_device.emulator_runtime, "wait_for_boot", lambda *_args: None)

    device = live_recovery_device.RecoveryDevice(
        runner=runner,
        adb="adb",
        emulator="emulator",
        avd="Pixel_9_Isolated",
        original_emulator=original,
        original_serial="emulator-5554",
        prior_recovery_emulator=recovered,
        prior_recovery_serial="emulator-5558",
        persist_resources=lambda **_resources: True,
        fence_server=lambda: None,
    ).open()

    assert device.serial == "emulator-5558"
    assert device.emulator == recovered
    assert not device.launched
    runner.Popen.assert_not_called()


def test_half_saved_prior_identity_without_survivor_does_not_block_recovery(
    monkeypatch: pytest.MonkeyPatch,
):
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed("List of devices attached\n")
    runner.Popen.side_effect = RuntimeError("boot requested")
    prior = ProcessIdentity(102760, 10.0, "Pixel_9_Isolated")
    monkeypatch.setattr(live_recovery_device, "observe_process", lambda _identity: ProcessObservation(ProcessObservationKind.ABSENT))
    with pytest.raises(RuntimeError, match="boot requested"):
        live_recovery_device.RecoveryDevice(
            runner=runner,
            adb="adb",
            emulator="emulator",
            avd="Pixel_9_Isolated",
            original_emulator=None,
            original_serial=None,
            prior_recovery_emulator=prior,
            prior_recovery_serial=None,
            persist_resources=lambda **_resources: True,
            fence_server=lambda: None,
            process_scan=lambda _avd: [],
        ).open()
    runner.Popen.assert_called_once()


def _process(port: str) -> psutil.Process:
    process = MagicMock(spec=psutil.Process)
    process.cmdline.return_value = ["emulator", "-avd", "Pixel_9_Isolated", "-port", port]
    return process
