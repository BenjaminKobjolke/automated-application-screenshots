"""Bounded wake, keyguard dismissal, and lock-state observation for one Android device."""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass

from .android_emulator_runtime import CommandRunner, run_adb
from .live_types import LiveError

_LOCK_COMMANDS = (
    ("input", "keyevent", "KEYCODE_WAKEUP"),
    ("wm", "dismiss-keyguard"),
)
_LOCK_OBSERVATIONS = (
    ("power", ("shell", "dumpsys", "power")),
    ("window policy", ("shell", "dumpsys", "window", "policy")),
)
_WAKEFULNESS = re.compile(r"\bmWakefulness\s*=\s*(Awake|Asleep|Dozing|Dreaming)\b", re.I)
_KEYGUARD = re.compile(
    r"\b(?:mShowingLockscreen|mKeyguardShowing|KeyguardStateMonitor\s+mIsShowing)"
    r"\s*=\s*(true|false)\b",
    re.I,
)
_KEYGUARD_CONTEXT = re.compile(r".{0,48}(?:keyguard|lockscreen|mShowingLockscreen|mKeyguardShowing).{0,80}", re.I)


@dataclass(frozen=True)
class DeviceLockState:
    """Power and keyguard facts; None means Android did not provide that fact."""

    awake: bool | None
    keyguard_showing: bool | None
    error: str | None = None

    @property
    def locked(self) -> bool | None:
        """Return true for a known sleeping/locked state, false only when both are clear."""
        if self.awake is False or self.keyguard_showing is True:
            return True
        if self.awake is True and self.keyguard_showing is False:
            return False
        return None


def parse_device_lock_state(power_output: str, window_policy_output: str) -> DeviceLockState:
    """Parse bounded dumpsys output without interpreting missing fields as unlocked."""
    wakefulness = _WAKEFULNESS.search(power_output)
    keyguard_matches = list(_KEYGUARD.finditer(window_policy_output))
    awake = (
        None
        if wakefulness is None
        else wakefulness.group(1).casefold() in {"awake", "dreaming"}
    )
    keyguard = None
    if keyguard_matches:
        keyguard = any(match.group(1).casefold() == "true" for match in keyguard_matches)
    errors = []
    if wakefulness is None:
        detail = power_output.strip().replace("\n", " ")[:160]
        errors.append(f"power state was not readable{': ' + detail if detail else ''}")
    if keyguard is None:
        excerpts = [match.group(0).strip() for match in _KEYGUARD_CONTEXT.finditer(window_policy_output)]
        detail = " | ".join(excerpts)[:240] or window_policy_output.strip().replace("\n", " ")[:160]
        errors.append(f"keyguard state was not readable{': ' + detail if detail else ''}")
    return DeviceLockState(awake, keyguard, "; ".join(errors) or None)


def observe_device_lock(
    runner: CommandRunner, adb: str, serial: str, timeout: float = 5.0
) -> DeviceLockState:
    """Read power and keyguard independently, sharing one absolute command deadline."""
    deadline = time.monotonic() + min(timeout, 30.0)
    outputs: dict[str, str] = {}
    errors: list[str] = []
    for label, command in _LOCK_OBSERVATIONS:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            errors.append(f"{label} state query exceeded its deadline")
            continue
        try:
            result = run_adb(
                runner,
                [adb, "-s", serial, *command],
                capture_output=True,
                check=False,
                text=True,
                timeout=remaining,
            )
        except (LiveError, subprocess.SubprocessError, OSError) as error:
            errors.append(f"{label}: {error}")
            continue
        if result.returncode != 0:
            errors.append(f"{label}: {(result.stderr or 'adb returned a failure').strip()}")
        else:
            outputs[label] = result.stdout
    parsed = parse_device_lock_state(outputs.get("power", ""), outputs.get("window policy", ""))
    detail = "; ".join([*errors, *([parsed.error] if parsed.error else [])]) or None
    return DeviceLockState(parsed.awake, parsed.keyguard_showing, detail)


def wake_and_dismiss(
    runner: CommandRunner, adb: str, serial: str, timeout: float = 30.0
) -> None:
    """Wake and dismiss keyguard on the selected serial within one absolute deadline."""
    deadline = time.monotonic() + min(timeout, 30.0)
    for command in _LOCK_COMMANDS:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LiveError("Android wake and keyguard recovery exceeded its 30 second deadline")
        try:
            run_adb(
                runner,
                [adb, "-s", serial, "shell", *command],
                capture_output=True,
                check=True,
                text=True,
                timeout=remaining,
            )
        except subprocess.CalledProcessError as error:
            detail = str(error.stderr or error).strip()
            raise LiveError(f"Android wake/keyguard command failed: {detail}") from error

