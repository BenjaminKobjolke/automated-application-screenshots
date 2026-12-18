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

from collections.abc import Callable
from datetime import date, datetime, time, timezone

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
    """Display settings of one simulator for the length of a batch or recording."""

    def __init__(
        self,
        control: SimulatorDeviceControl,
        profile: MediaProfile,
        boot_timeout: float,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._control = control
        self._profile = profile
        self._boot_timeout = boot_timeout
        self._today = today
        self._saved: dict[str, object] = {}
        self._locale_changed = False

    def prepare(self) -> None:
        """Record the current settings, then apply appearance and Dynamic Type."""
        control = self._control
        self._saved = {
            "appearance": control.appearance(),
            "content_size": control.content_size(),
            "locale": control.system_locale(),
        }
        control.set_appearance(self._profile.appearance)
        control.set_content_size(self._profile.content_size)

    def use_locale(self, locale: MediaLocale) -> None:
        """Switch the system language and region (rebooting if needed) and fix the status bar."""
        wanted = SystemLocale((locale.store_locale,), locale.region)
        if self._control.system_locale() != wanted:
            self._control.set_system_locale(wanted)
            self._locale_changed = True
            self._control.reboot(self._boot_timeout)
            # A reboot resets the display settings.
            self._control.set_appearance(self._profile.appearance)
            self._control.set_content_size(self._profile.content_size)
        self._control.override_status_bar(self.status_bar_value())

    def status_bar_value(self) -> str:
        """The ``--time`` value: today at the profile's time."""
        return status_bar_instant(self._profile.status_bar_time, self._today())

    def restore(self, booted_here: bool) -> None:
        """Undo every change; each step is attempted even if one fails."""
        control = self._control
        steps: list[tuple[str, Callable[[], None]]] = [
            # simctl cannot read overrides back, so the status bar is cleared, not restored.
            ("status bar", control.clear_status_bar)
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
        for name, step in steps:
            try:
                step()
            except SimulatorError as error:
                AppLogger.warning(f"could not restore simulator {name}: {error}")
