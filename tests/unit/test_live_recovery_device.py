"""Safety tests for bounded recovery emulator access."""

import subprocess
from unittest.mock import MagicMock

import psutil
import pytest
from android_fakes import completed

from screenshot_tool import live_recovery_device
from screenshot_tool.android_emulator_owned import ProcessIdentity
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessObservation, ProcessObservationKind


def test_recovery_reuses_only_recorded_process_serial_and_avd(monkeypatch: pytest.MonkeyPatch):
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed(
        "List of devices attached\nemulator-5556\tdevice\n"
    )
    runner.run.side_effect = [
        completed("List of devices attached\nemulator-5556\tdevice\n"),
        completed("Pixel_9_Isolated\n"),
    ]
    identity = ProcessIdentity(123, 1.0, "Pixel_9_Isolated")
    monkeypatch.setattr(
        live_recovery_device,
        "observe_process",
        lambda candidate: ProcessObservation(
            ProcessObservationKind.MATCHING,
            _process() if candidate == identity else None,
        ),
    )
    waits = []
    monkeypatch.setattr(
        live_recovery_device.emulator_runtime, "wait_for_boot", lambda *_args: waits.append(True)
    )
    persisted = []

    device = live_recovery_device.RecoveryDevice(
        runner=runner,
        adb="adb",
        emulator="emulator",
        avd="Pixel_9_Isolated",
        original_emulator=identity,
        original_serial="emulator-5556",
        persist_resources=lambda **resources: persisted.append(resources) or True,
        fence_server=lambda: None,
    ).open()

    assert device.serial == "emulator-5556"
    assert not device.launched
    runner.Popen.assert_not_called()
    assert waits == [True]


def test_cleanup_only_request_confirms_absence_without_cold_boot():
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed("List of devices attached\n")
    device = live_recovery_device.RecoveryDevice(
        runner=runner,
        adb="adb",
        emulator="emulator",
        avd="Pixel_9_Isolated",
        original_emulator=None,
        original_serial=None,
        persist_resources=lambda **_resources: True,
        fence_server=lambda: None,
        process_scan=lambda _avd: [],
    ).open(boot_if_missing=False)

    assert device is None
    assert runner.run.call_count == 1
    runner.Popen.assert_not_called()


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


@pytest.mark.parametrize("state", ["offline", "unauthorized"])
def test_recovery_refuses_offline_occupant_without_launching(
    state: str, monkeypatch: pytest.MonkeyPatch
):
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed(
        f"List of devices attached\nemulator-5554\t{state}\n"
    )
    monkeypatch.setattr(live_recovery_device, "observe_process", lambda _identity: _absent())
    persist = []
    fenced = []

    with pytest.raises(LiveError, match="offline"):
        live_recovery_device.RecoveryDevice(
            runner=runner,
            adb="adb",
            emulator="emulator",
            avd="Pixel_9_Isolated",
            original_emulator=None,
            original_serial=None,
            persist_resources=lambda **resources: persist.append(resources) or True,
            fence_server=lambda: fenced.append(True),
        ).open()

    runner.Popen.assert_not_called()
    assert persist == []
    assert fenced == [True]


def test_recovery_refuses_unowned_same_avd_device_before_launching():
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [
        completed("List of devices attached\nemulator-5554\tdevice\n"),
        completed("Pixel_9_Isolated\n"),
    ]
    launches = []
    runner.Popen.side_effect = lambda *args, **kwargs: launches.append((args, kwargs))

    with pytest.raises(LiveError, match="occupied by an unowned emulator"):
        live_recovery_device.RecoveryDevice(
            runner=runner,
            adb="adb",
            emulator="emulator",
            avd="Pixel_9_Isolated",
            original_emulator=None,
            original_serial=None,
            persist_resources=lambda **_resources: True,
            fence_server=lambda: None,
        ).open()

    assert launches == []


def test_recovery_refuses_malformed_device_inventory_before_launching():
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed("unexpected header\nemulator-5554\tdevice\n")

    with pytest.raises(LiveError, match="inventory is unreadable"):
        live_recovery_device.RecoveryDevice(
            runner=runner,
            adb="adb",
            emulator="emulator",
            avd="Pixel_9_Isolated",
            original_emulator=None,
            original_serial=None,
            persist_resources=lambda **_resources: True,
            fence_server=lambda: None,
        ).open()

    runner.Popen.assert_not_called()


def test_recovery_launch_binds_expected_port_and_checks_its_avd(
    monkeypatch: pytest.MonkeyPatch,
):
    runner = MagicMock(spec=subprocess)
    process = MagicMock(spec=subprocess.Popen)
    process.pid = 456
    process.poll.return_value = None
    runner.Popen.return_value = process
    runner.run.side_effect = [
        completed("List of devices attached\n"),
        completed(
            "List of devices attached\nemulator-5558\tdevice\nemulator-5554\tdevice\n"
        ),
        completed("Pixel_9_Isolated\n"),
    ]
    identity = ProcessIdentity(456, 1.0, "Pixel_9_Isolated")
    monkeypatch.setattr(ProcessIdentity, "capture", lambda *_args: identity)
    monkeypatch.setattr(
        live_recovery_device,
        "observe_process",
        lambda _identity: ProcessObservation(
            ProcessObservationKind.MATCHING, _process("5554")
        ),
    )
    monkeypatch.setattr(live_recovery_device, "port_is_available", lambda _port: True)
    monkeypatch.setattr(live_recovery_device.emulator_runtime, "wait_for_boot", lambda *_args: None)
    saved = []

    def persist(**_resources):
        saved.append(_resources)
        return True

    device = live_recovery_device.RecoveryDevice(
        runner=runner,
        adb="adb",
        emulator="emulator",
        avd="Pixel_9_Isolated",
        original_emulator=None,
        original_serial=None,
        persist_resources=persist,
        fence_server=lambda: None,
        process_scan=lambda _avd: (),
    ).open()

    command = runner.Popen.call_args.args[0]
    assert command[command.index("-port") + 1] == "5554"
    assert "-no-snapshot-load" in command
    assert "-wipe-data" not in command
    assert device.serial == "emulator-5554"
    assert runner.run.call_args.args[0][2] == "emulator-5554"
    assert device.launched
    assert len(saved) == 2
    assert saved[0]["recovery_emulator"] == identity
    assert saved[1]["recovery_serial"] == "emulator-5554"


def test_failed_process_identity_persistence_stops_only_spawned_process(
    monkeypatch: pytest.MonkeyPatch,
):
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed("List of devices attached\n")
    process = MagicMock(spec=subprocess.Popen)
    process.pid = 456
    process.poll.return_value = None
    runner.Popen.return_value = process
    identity = ProcessIdentity(456, 1.0, "Pixel_9_Isolated")
    monkeypatch.setattr(ProcessIdentity, "capture", lambda *_args: identity)
    monkeypatch.setattr(
        live_recovery_device,
        "observe_process",
        lambda _identity: ProcessObservation(ProcessObservationKind.MATCHING, _process("5554")),
    )
    monkeypatch.setattr(live_recovery_device, "port_is_available", lambda _port: True)

    with pytest.raises(LiveError, match="identity could not be persisted"):
        live_recovery_device.RecoveryDevice(
            runner=runner,
            adb="adb",
            emulator="emulator",
            avd="Pixel_9_Isolated",
            original_emulator=None,
            original_serial=None,
            persist_resources=lambda **_resources: False,
            fence_server=lambda: None,
            process_scan=lambda _avd: [],
        ).open()

    process.terminate.assert_called_once_with()
    process.wait.assert_called_once_with(timeout=3.0)
    assert runner.run.call_count == 1


def _absent():
    return ProcessObservation(ProcessObservationKind.ABSENT)


def _process(port="5556"):
    process = MagicMock(spec=psutil.Process)
    process.cmdline.return_value = ["emulator", "-avd", "Pixel_9_Isolated", "-port", port]
    return process
