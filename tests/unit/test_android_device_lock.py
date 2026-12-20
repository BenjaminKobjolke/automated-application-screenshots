"""Android power and keyguard state parsing regressions."""

import subprocess
from unittest.mock import MagicMock

import pytest
from android_fakes import completed

from screenshot_tool.android_device_lock import parse_device_lock_state
from screenshot_tool.android_device_lock import wake_and_dismiss as wake_device


def test_lock_observation_parses_awake_and_visible_keyguard():
    state = parse_device_lock_state(
        "mWakefulness=Awake\n", "mShowingLockscreen=true\nmKeyguardShowing=true\n"
    )

    assert state.awake is True
    assert state.keyguard_showing is True
    assert state.locked is True


def test_lock_observation_preserves_unknown_fields():
    state = parse_device_lock_state("power unavailable", "window policy unavailable")

    assert state.awake is None
    assert state.keyguard_showing is None
    assert state.locked is None
    assert "power unavailable" in (state.error or "")


def test_lock_observation_does_not_call_missing_keyguard_fields_unlocked():
    state = parse_device_lock_state("mWakefulness=Awake\n", "Window policy dump\n")

    assert state.awake is True
    assert state.keyguard_showing is None
    assert state.locked is None


def test_archived_policy_heading_retains_keyguard_context_without_guessing():
    state = parse_device_lock_state(
        "mWakefulness=Awake", "WINDOW MANAGER POLICY STATE\n  KeyguardServiceDelegate: showing state unavailable"
    )

    assert state.keyguard_showing is None
    assert "KeyguardServiceDelegate" in (state.error or "")


# Trimmed from a real `dumpsys window policy` of the isolated Pixel 9 emulator (ticket 21043).
_KEYGUARD_MONITOR_POLICY = """WINDOW MANAGER POLICY STATE (dumpsys window policy)
    mKeyguardOccluded=false mKeyguardOccludedChanged=false mPendingKeyguardOccluded=false
    KeyguardServiceDelegate
      showing={showing}
      deviceHasKeyguard=true
      KeyguardStateMonitor
        mIsShowing={showing}
        mSimSecure=false
"""


@pytest.mark.parametrize(("showing", "locked"), [("false", False), ("true", True)])
def test_lock_observation_reads_keyguard_state_monitor(showing, locked):
    state = parse_device_lock_state(
        "mWakefulness=Awake", _KEYGUARD_MONITOR_POLICY.format(showing=showing)
    )

    assert state.keyguard_showing is locked
    assert state.locked is locked
    assert state.error is None


def test_is_showing_outside_keyguard_state_monitor_stays_unknown():
    state = parse_device_lock_state("mWakefulness=Awake", "OtherWindow\n  mIsShowing=false\n")

    assert state.keyguard_showing is None
    assert state.locked is None


def test_unknown_policy_excerpt_is_capped():
    state = parse_device_lock_state("mWakefulness=Awake", "Keyguard " + "x" * 1000)

    assert state.keyguard_showing is None
    assert len(state.error or "") < 400


def test_lock_observation_detects_sleep_without_keyguard():
    state = parse_device_lock_state("mWakefulness=Asleep\n", "mShowingLockscreen=false\n")

    assert state.awake is False
    assert state.keyguard_showing is False
    assert state.locked is True


def test_repeated_wake_does_not_change_stay_on_setting():
    runner = MagicMock(spec=subprocess)
    runner.run.return_value = completed()

    wake_device(runner, "adb", "emulator-5554")

    assert [call.args[0] for call in runner.run.call_args_list] == [
        ["adb", "-s", "emulator-5554", "shell", "input", "keyevent", "KEYCODE_WAKEUP"],
        ["adb", "-s", "emulator-5554", "shell", "wm", "dismiss-keyguard"],
    ]
