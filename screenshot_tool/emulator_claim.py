"""Policies that guard emulator lifecycle operations with ownership evidence."""

from __future__ import annotations

from dataclasses import dataclass

from screenshot_tool.live_reservations import AvdReservation, ReservationStore
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity


@dataclass(frozen=True)
class OwnedClaim:
    """The reservation and generation that may create and use one AVD."""

    store: ReservationStore
    generation: str
    avd: str

    def current(self) -> AvdReservation:
        """Return this generation's active reservation or fail before a side effect."""
        try:
            return self.store.require_current(self.avd, self.generation)
        except RuntimeError as error:
            raise LiveError("generation fenced") from error

    def record_emulator(self, identity: ProcessIdentity) -> None:
        """Persist the launched emulator identity before waiting for adb."""
        self._update(emulator=identity)

    def record_serial(self, serial: str) -> None:
        """Persist the serial returned for this generation's emulator."""
        self._update(serial=serial)

    def _update(self, **changes: object) -> None:
        if not self.store.update(self.avd, self.generation, **changes):
            raise LiveError("generation fenced")

    def recorded_emulator(self) -> ProcessIdentity | None:
        """Return the process identity currently recorded by this reservation."""
        return self.current().emulator

    def recorded_serial(self) -> str | None:
        """Return the serial currently recorded by this reservation."""
        return self.current().serial

    def owns_process(self) -> bool:
        """Return true only while the recorded emulator identity still matches."""
        identity = self.recorded_emulator()
        return identity is not None and identity.is_alive_match()

    def validate_serial(self, serial: str, avd: str) -> bool:
        """Accept only this generation's live process and its recorded AVD serial."""
        return (
            avd == self.avd
            and serial == self.recorded_serial()
            and self.owns_process()
        )


@dataclass(frozen=True)
class RegistryGuard:
    """Keep ordinary local sessions away from AVDs reserved by shared callers."""

    store: ReservationStore

    def require_available(self, avd: str) -> None:
        """Raise when an owner or corrupt reservation holds the requested AVD."""
        reservation = self.store.held_avd(avd)
        if reservation is not None:
            owner_kind = "recovery" if reservation.recovery_digest is not None else "owned session"
            article = "a" if owner_kind == "recovery" else "an"
            raise LiveError(f"Android AVD {avd} is reserved by {article} {owner_kind}")

    def serial_is_available(self, avd: str) -> bool:
        """Return whether the AVD associated with a listed serial can be used."""
        return self.store.held_avd(avd) is None


EmulatorClaim = OwnedClaim | RegistryGuard
