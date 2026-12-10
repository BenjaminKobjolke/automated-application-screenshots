"""Tests for emulators that adb lists as unauthorized and transient boot query failures."""

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from android_fakes import completed, env_with_sdk, fake_sdk

from screenshot_tool import android_emulator_runtime
from screenshot_tool.android_emulator import AndroidEmulator
from screenshot_tool.live_types import LiveError

_UNAUTHORIZED = "emulator-5554 is unauthorized in adb"


class FakeClock:
    """Monotonic clock that only moves when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 1.0)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(android_emulator_runtime.time, "monotonic", fake.monotonic)
    monkeypatch.setattr(android_emulator_runtime.time, "sleep", fake.sleep)
    return fake


def test_wait_for_serial_fails_fast_when_new_serial_stays_unauthorized(clock: FakeClock):
    start = clock.now

    with pytest.raises(LiveError, match=_UNAUTHORIZED) as error:
        android_emulator_runtime.wait_for_serial(
            None, 900, lambda _remaining: {"emulator-5554": "unauthorized"}
        )

    assert "Allow USB debugging" in str(error.value)
    assert 60 <= clock.now - start < 120


def test_wait_for_serial_returns_serial_authorized_within_grace(clock: FakeClock):
    states = iter([{"emulator-5554": "unauthorized"}] * 30 + [{"emulator-5554": "device"}])

    serial = android_emulator_runtime.wait_for_serial(None, 900, lambda _remaining: next(states))

    assert serial == "emulator-5554"


def test_wait_for_serial_ignores_preexisting_unauthorized_serial(clock: FakeClock):
    with pytest.raises(TimeoutError, match="did not connect to adb before timeout"):
        android_emulator_runtime.wait_for_serial(
            None,
            120,
            lambda _remaining: {"emulator-5554": "unauthorized"},
            ignore={"emulator-5554"},
        )


def test_wait_for_boot_treats_failed_getprop_as_not_booted(clock: FakeClock):
    runner = MagicMock(spec=subprocess)
    runner.run.side_effect = [completed(), completed(returncode=1), completed("1\n")]

    android_emulator_runtime.wait_for_boot(runner, "adb", "emulator-5554", 30)

    assert runner.run.call_count == 3
    assert runner.run.call_args.kwargs["check"] is False


def test_wait_for_boot_fails_fast_when_getprop_says_unauthorized(clock: FakeClock):
    runner = MagicMock(spec=subprocess)
    unauthorized = completed(returncode=1, stderr="error: device unauthorized.\n")
    runner.run.side_effect = [completed(), *[unauthorized] * 200]
    start = clock.now

    with pytest.raises(LiveError, match=_UNAUTHORIZED):
        android_emulator_runtime.wait_for_boot(runner, "adb", "emulator-5554", 900)

    assert 60 <= clock.now - start < 120


def test_adb_device_states_parses_emulator_states():
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed(
        "List of devices attached\n"
        "emulator-5554\tdevice product:sdk_gphone64\n"
        "emulator-5556\tunauthorized\n"
        "emulator-5558\toffline\n"
        "R5CT123\tdevice product:phone\n"
    )

    assert android_emulator_runtime.adb_device_states(runner, "adb") == {
        "emulator-5554": "device",
        "emulator-5556": "unauthorized",
        "emulator-5558": "offline",
    }


def test_ensure_ignores_unauthorized_emulator_listed_before_launch(
    tmp_path: Path, clock: FakeClock
):
    sdk = fake_sdk(tmp_path / "sdk")
    runner = MagicMock(spec=subprocess)
    runner.Popen.return_value.poll.return_value = None
    other_unauthorized = completed("List of devices attached\nemulator-5556\tunauthorized\n")
    runner.run.side_effect = [
        other_unauthorized,
        # The other project's emulator stays unauthorized past the grace period.
        *[other_unauthorized] * 90,
        completed("List of devices attached\nemulator-5556\tunauthorized\nemulator-5554\tdevice\n"),
        completed(),
        completed("1\n"),
        completed("0\n"),
        completed(),
        completed(),
        completed(),
    ]
    emulator = AndroidEmulator(runner=runner, environ=env_with_sdk(sdk))

    assert emulator.ensure("Pixel_9", headless=True, timeout=900) == "emulator-5554"
    runner.Popen.assert_called_once()
