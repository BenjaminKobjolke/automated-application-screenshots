"""Machine-wide, generation-scoped reservations for Android virtual devices."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, replace
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from screenshot_tool.app_logger import AppLogger
from screenshot_tool.file_lock import file_lock
from screenshot_tool.live_ownership import RESERVATION_DIR_ENV
from screenshot_tool.live_recovery_types import RECOVERY_LOCK_SECONDS
from screenshot_tool.process_tree import ProcessIdentity

if TYPE_CHECKING:
    from screenshot_tool.live_recovery_store import RecoveryBinding, RecoveryStore


class ReservationState(str, Enum):
    """Lifecycle state of an AVD claim."""

    STARTING = "starting"
    READY = "ready"
    STOPPING = "stopping"
    ERROR = "error"


@dataclass(frozen=True)
class AvdReservation:
    """Persisted evidence that one generation holds an AVD."""

    owner: str
    generation: str
    avd: str
    folder: str
    state: ReservationState = ReservationState.STARTING
    ready: bool = False
    server: ProcessIdentity | None = None
    emulator: ProcessIdentity | None = None
    serial: str | None = None
    recovery_digest: str | None = None

    def names_generation(self, generation: str) -> bool:
        """Return true when this readable reservation still belongs to the generation."""
        return self.state is not ReservationState.ERROR and self.generation == generation

    def is_active(self, generation: str) -> bool:
        """Return true while the generation holds this reservation and is not being stopped."""
        return self.state is not ReservationState.STOPPING and self.names_generation(generation)


class ReservationStore:
    """Exclusive-create registry with generation-checked mutations."""

    def __init__(self, directory: Path | None = None) -> None:
        configured = os.environ.get(RESERVATION_DIR_ENV)
        self.directory = directory or (
            Path(configured).expanduser() if configured else Path.home() / ".screenshot-tool" / "live-reservations"
        )

    @staticmethod
    def _key(avd: str) -> str:
        return hashlib.sha256(avd.encode("utf-8")).hexdigest()

    def reservation_path(self, avd: str) -> Path:
        """Return the deterministic path used for an AVD reservation."""
        return self.directory / f"avd-{self._key(avd)}.json"

    def owned_cleanup_lock(
        self, *, timeout: float = RECOVERY_LOCK_SECONDS
    ) -> AbstractContextManager[None]:
        """Return the shared bounded lock used by legacy cleanup and recovery."""
        return file_lock(self.directory / "owned-cleanup.lock", timeout=timeout)

    def acquire(self, avd: str, owner: str, generation: str, folder: Path) -> AvdReservation | None:
        """Atomically create a starting reservation, or return None when occupied."""
        self.directory.mkdir(parents=True, exist_ok=True)
        reservation = AvdReservation(owner, generation, avd, str(folder.resolve()))
        path = self.reservation_path(avd)
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return None
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(self._to_data(reservation), handle, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError:
            AppLogger.error(f"Failed writing AVD reservation for {avd}")
            # A partially written claim remains occupied and reads as error.
            raise
        return reservation

    def update(
        self,
        avd: str,
        generation: str,
        *,
        state: ReservationState | None = None,
        ready: bool | None = None,
        server: ProcessIdentity | None = None,
        emulator: ProcessIdentity | None = None,
        serial: str | None = None,
    ) -> bool:
        """Atomically update a reservation only while its generation is current."""
        path = self.reservation_path(avd)
        with file_lock(path.with_suffix(".lock")):
            current = self._read(path, avd)
            if current is None:
                return False
            if not current.names_generation(generation):
                return False
            if current.recovery_digest is not None:
                return False
            # Once cleanup fences a generation, only its stop/error transitions may land.
            if current.state is ReservationState.STOPPING and (
                state not in {None, ReservationState.STOPPING, ReservationState.ERROR}
                or ready
                or server is not None
                or emulator is not None
                or serial is not None
            ):
                return False
            changes: dict[str, Any] = {}
            if state is not None:
                changes["state"] = state
            if ready is not None:
                changes["ready"] = ready
            if server is not None:
                changes["server"] = server
            if emulator is not None:
                changes["emulator"] = emulator
            if serial is not None:
                changes["serial"] = serial
            updated = replace(current, **changes)
            self._write_atomic(path, updated)
            return True

    def require_current(self, avd: str, generation: str) -> AvdReservation:
        """Return the matching reservation or fail closed when fenced or corrupt."""
        reservation = self.held_avd(avd)
        if reservation is None or not reservation.is_active(generation):
            raise RuntimeError("generation fenced")
        return reservation

    def release(self, avd: str, generation: str) -> bool:
        """Release only the current generation's reservation."""
        path = self.reservation_path(avd)
        with file_lock(path.with_suffix(".lock")):
            current = self._read(path, avd)
            if current is None:
                return False
            if not current.names_generation(generation):
                return False
            if current.recovery_digest is not None:
                return False
            path.unlink(missing_ok=True)
            return True

    def claim_recovery(self, binding: RecoveryBinding) -> bool:
        """Fence only a fully evidenced error reservation for the exact recovery request."""
        from screenshot_tool.live_recovery_reservation import claim_recovery

        return claim_recovery(self, binding)

    def update_recovery(
        self,
        binding: RecoveryBinding,
        *,
        server: ProcessIdentity | None = None,
        emulator: ProcessIdentity | None = None,
        serial: str | None = None,
    ) -> bool:
        """Update recorded resources only while this exact recovery claim remains fenced."""
        from screenshot_tool.live_recovery_reservation import update_recovery

        return update_recovery(self, binding, server=server, emulator=emulator, serial=serial)

    def fail_recovery(self, binding: RecoveryBinding) -> bool:
        """Return an uncertain exact recovery attempt to ERROR while preserving its claim."""
        from screenshot_tool.live_recovery_reservation import fail_recovery

        return fail_recovery(self, binding)

    def finalize_recovery(
        self, binding: RecoveryBinding, *, recovery_store: RecoveryStore
    ) -> bool:
        """Release the exact recovery claim after its durable completion receipt exists."""
        from screenshot_tool.live_recovery_reservation import finalize_recovery

        return finalize_recovery(self, binding, recovery_store=recovery_store)

    def list(self) -> list[AvdReservation]:
        """List all reservation files, including corrupt files represented as errors."""
        self.directory.mkdir(parents=True, exist_ok=True)
        reservations: list[AvdReservation] = []
        for path in sorted(self.directory.glob("avd-*.json")):
            reservation = self._read(path)
            if reservation is not None:
                reservations.append(reservation)
        return reservations

    def held_avd(self, avd: str) -> AvdReservation | None:
        """Return a held reservation; a corrupt record is represented as error."""
        path = self.reservation_path(avd)
        if not path.exists():
            return None
        return self._read(path, avd)

    @staticmethod
    def _to_data(reservation: AvdReservation) -> dict[str, Any]:
        data = asdict(reservation)
        data["state"] = reservation.state.value
        return data

    @staticmethod
    def _identity(data: dict[str, Any] | None) -> ProcessIdentity | None:
        if data is None:
            return None
        return ProcessIdentity(**data)

    @classmethod
    def _from_data(cls, data: dict[str, Any]) -> AvdReservation:
        return AvdReservation(
            owner=data["owner"],
            generation=data["generation"],
            avd=data["avd"],
            folder=data["folder"],
            state=ReservationState(data["state"]),
            ready=bool(data.get("ready", False)),
            server=cls._identity(data.get("server")),
            emulator=cls._identity(data.get("emulator")),
            serial=data.get("serial"),
            recovery_digest=data.get("recovery_digest"),
        )

    @classmethod
    def _read(cls, path: Path, avd: str | None = None) -> AvdReservation | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls._from_data(data)
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            if avd is None:
                try:
                    avd = json.loads(path.read_text(encoding="utf-8")).get("avd")
                except (OSError, ValueError, TypeError, AttributeError):
                    avd = None
            fallback_avd = avd or path.stem.removeprefix("avd-")
            AppLogger.warning(f"Corrupt AVD reservation treated as occupied: {fallback_avd}")
            return AvdReservation("", "", fallback_avd, "", ReservationState.ERROR)

    @classmethod
    def _write_atomic(cls, path: Path, reservation: AvdReservation) -> None:
        descriptor, temporary_name = tempfile.mkstemp(prefix=f"{path.stem}-", suffix=".tmp", dir=path.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(cls._to_data(reservation), handle, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
