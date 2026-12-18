"""The simulator display state for store media, set per locale and restored afterwards.

Store media show the app as a customer in that locale sees it, so besides the app's own
language the simulator's system language and region are switched per locale (they shape
the status bar's clock and the iPad's date, and system UI). That change only applies
after a reboot. The status bar is fixed to one date and time, full bars and a full
battery; appearance and Dynamic Type follow the profile.

Everything changed is recorded first and restored at the end, step by step, even when a
step fails. A simulator is shut down only if this tool booted it.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
from collections.abc import Callable
from datetime import date, datetime, time, timezone
from pathlib import Path

from .app_logger import AppLogger
from .ios_media_ownership import dedicated_device
from .ios_media_profile import MediaLocale, MediaProfile
from .ios_simulator import SimulatorError
from .ios_simulator_device import STATUS_BAR_FLAGS, SimulatorDeviceControl, SystemLocale

__all__ = ["MediaDisplay", "dedicated_device", "display_facts", "status_bar_instant"]


def display_facts(profile: MediaProfile, day: date) -> dict[str, object]:
    """What the media show besides the app, for the run record."""
    return {
        "appearance": profile.appearance,
        "content_size": profile.content_size,
        "status_bar": {
            "time": profile.status_bar_time,
            "date": day.isoformat(),
            "flags": list(STATUS_BAR_FLAGS),
        },
        "system_locale": "per store locale (AppleLanguages, AppleLocale)",
    }


def status_bar_instant(time_text: str, day: date) -> str:
    """``9:41`` on ``day`` in the host's time zone, as the UTC instant simctl expects.

    Simulators show the host's time zone, so a local 9:41 is converted to UTC.
    """
    try:
        hours, minutes = (int(part) for part in time_text.split(":"))
        local = datetime.combine(day, time(hours, minutes)).astimezone()
    except ValueError as error:
        raise SimulatorError(f"status_bar_time must look like 9:41, got {time_text!r}") from error
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class MediaDisplay:
    """Display settings of one simulator for the length of a batch or recording.

    The original settings are also written to ``state_file`` (next to the simulator's
    lock) before anything changes. A run killed outright leaves that file behind, and the
    next run takes the original settings from it instead of reading the media settings
    the killed run left on the device.
    """

    def __init__(
        self,
        control: SimulatorDeviceControl,
        profile: MediaProfile,
        boot_timeout: float,
        today: Callable[[], date] = date.today,
        state_file: Path | None = None,
    ) -> None:
        self._control = control
        self._profile = profile
        self._boot_timeout = boot_timeout
        self._today = today
        self._state_file = state_file
        self._saved: dict[str, object] = {}
        self._locale_changed = False
        self._booted_by_killed_run = False

    def prepare(self, booted_here: bool = False) -> None:
        """Record the original settings, then apply appearance and Dynamic Type.

        ``booted_here`` is saved too: if this run is killed, the next one shuts the
        simulator down again instead of leaving it running for good.
        """
        control = self._control
        leftover = self._load_state()
        if leftover is not None:
            AppLogger.warning(
                "a killed run left this simulator changed; restoring its saved settings"
            )
            self._saved, self._locale_changed = leftover, True
            self._booted_by_killed_run = bool(leftover.get("booted_by_run"))
            if booted_here and not self._booted_by_killed_run:
                leftover["booted_by_run"] = True  # this run booted it: a later run shuts it
                self._store_state()
        else:
            self._saved = {
                "appearance": control.appearance(),
                "content_size": control.content_size(),
                "locale": control.system_locale(),
                "booted_by_run": booted_here,
            }
            self._store_state()
        control.set_appearance(self._profile.appearance)
        control.set_content_size(self._profile.content_size)

    def use_locale(self, locale: MediaLocale) -> None:
        """Switch the system language and region (rebooting if needed) and fix the status bar."""
        wanted = SystemLocale((locale.store_locale,), locale.region)
        if self._control.system_locale() != wanted:
            self._locale_changed = True  # before the first write: a partial write is a change
            self._control.set_system_locale(wanted)
            self._control.reboot(self._boot_timeout)
            # A reboot resets the display settings.
            self._control.set_appearance(self._profile.appearance)
            self._control.set_content_size(self._profile.content_size)
        self._control.override_status_bar(self.status_bar_value())

    def status_bar_value(self) -> str:
        """The ``--time`` value: the run's date at the profile's time."""
        return status_bar_instant(self._profile.status_bar_time, self._today())

    def restore(self, booted_here: bool) -> None:
        """Undo every change; each step is attempted even if one fails or is interrupted.

        The device is booted first if a failed reboot left it shut down, since every
        other step needs a running simulator. An interruption (Ctrl-C, the deadline) is
        re-raised only after the last step.
        """
        control = self._control
        booted_here = booted_here or self._booted_by_killed_run
        if not self._saved:  # prepare never recorded anything, so nothing was changed
            steps: list[tuple[str, Callable[[], None]]] = (
                [("shutdown", control.shutdown)] if booted_here else []
            )
            self._run_steps(steps, None)
            return
        steps = [
            ("boot", lambda: control.ensure_booted(self._boot_timeout)),
            # simctl cannot read overrides back, so the status bar is cleared, not restored.
            ("status bar", control.clear_status_bar),
        ]
        appearance = self._saved.get("appearance")
        if appearance in ("light", "dark"):
            steps.append(("appearance", lambda: control.set_appearance(str(appearance))))
        content_size = self._saved.get("content_size")
        if isinstance(content_size, str) and content_size not in ("", "unknown"):
            steps.append(("content size", lambda: control.set_content_size(content_size)))
        locale = self._saved.get("locale")
        if self._locale_changed and isinstance(locale, SystemLocale):
            steps.append(("system locale", lambda: control.set_system_locale(locale)))
            if not booted_here:
                # It was running before; reboot so it runs with its own locale again.
                steps.append(("reboot", lambda: control.reboot(self._boot_timeout)))
        if booted_here:
            steps.append(("shutdown", control.shutdown))
        self._run_steps(steps, self._state_file)

    @staticmethod
    def _run_steps(steps: list[tuple[str, Callable[[], None]]], state: Path | None) -> None:
        """Run every step; delete ``state`` when all succeeded; re-raise an interruption last.

        The deadline's SIGALRM is held back until all of that is done (each simctl call has
        its own timeout); a pending alarm fires once the previous mask is back.
        """
        previous = _block_alarm()
        try:
            failed, interrupted = _each_step(steps)
            if not failed and state is not None:
                state.unlink(missing_ok=True)
        finally:
            if sys.platform != "win32" and previous is not None:
                signal.pthread_sigmask(signal.SIG_SETMASK, previous)
        if interrupted is not None:
            raise interrupted

    def _store_state(self) -> None:
        if self._state_file is None:
            return
        locale = self._saved["locale"]
        assert isinstance(locale, SystemLocale)
        payload = {
            "appearance": self._saved["appearance"],
            "content_size": self._saved["content_size"],
            "languages": list(locale.languages),
            "region": locale.region,
            "booted_by_run": bool(self._saved.get("booted_by_run")),
        }
        partial = self._state_file.with_suffix(".partial")
        partial.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(partial, self._state_file)

    def _load_state(self) -> dict[str, object] | None:
        if self._state_file is None or not self._state_file.is_file():
            return None
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            locale = SystemLocale(tuple(data["languages"]), str(data["region"]))
            return {
                "appearance": data["appearance"],
                "content_size": data["content_size"],
                "locale": locale,
                "booted_by_run": data.get("booted_by_run") is True,
            }
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise SimulatorError(
                f"unreadable saved simulator settings {self._state_file.name}: {error}; "
                "check the simulator by hand, then delete the file"
            ) from error


def _block_alarm() -> set[int | signal.Signals] | None:
    """Block SIGALRM (main thread only); the mask before, to put back."""
    if sys.platform == "win32" or threading.current_thread() is not threading.main_thread():
        return None
    return signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})


def _each_step(steps: list[tuple[str, Callable[[], None]]]) -> tuple[bool, BaseException | None]:
    interrupted: BaseException | None = None
    failed = False
    for name, step in steps:
        try:
            step()
        except SimulatorError as error:
            failed = True
            AppLogger.warning(f"could not restore simulator {name}: {error}")
        except BaseException as error:  # noqa: BLE001 - finish restoring, then re-raise
            failed = True
            AppLogger.warning(f"simulator {name} not restored: interrupted")
            interrupted = interrupted or error
    return failed, interrupted
