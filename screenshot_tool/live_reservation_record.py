"""One persisted AVD reservation and its file format."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from screenshot_tool.app_logger import AppLogger
from screenshot_tool.process_tree import ProcessIdentity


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
    launcher: ProcessIdentity | None = None
    emulator: ProcessIdentity | None = None
    serial: str | None = None
    recovery_digest: str | None = None

    def names_generation(self, generation: str) -> bool:
        """Return true when this readable reservation still belongs to the generation."""
        return self.state is not ReservationState.ERROR and self.generation == generation

    def is_active(self, generation: str) -> bool:
        """Return true while the generation holds this reservation and is not being stopped."""
        return self.state is not ReservationState.STOPPING and self.names_generation(generation)


def encode_reservation(reservation: AvdReservation) -> str:
    """Return the JSON text stored for a reservation."""
    data = asdict(reservation)
    data["state"] = reservation.state.value
    return json.dumps(data, sort_keys=True)


def read_reservation(path: Path, avd: str | None = None) -> AvdReservation:
    """Read one reservation file; a corrupt or unreadable one is returned as an error record."""
    try:
        return _from_data(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        if avd is None:
            try:
                avd = json.loads(path.read_text(encoding="utf-8")).get("avd")
            except (OSError, ValueError, TypeError, AttributeError):
                avd = None
        fallback_avd = avd or path.stem.removeprefix("avd-")
        AppLogger.warning(f"Corrupt AVD reservation treated as occupied: {fallback_avd}")
        return AvdReservation("", "", fallback_avd, "", ReservationState.ERROR)


def write_reservation(path: Path, reservation: AvdReservation) -> None:
    """Replace a reservation file atomically."""
    descriptor, temporary_name = tempfile.mkstemp(prefix=f"{path.stem}-", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(encode_reservation(reservation))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _from_data(data: dict[str, Any]) -> AvdReservation:
    return AvdReservation(
        owner=data["owner"],
        generation=data["generation"],
        avd=data["avd"],
        folder=data["folder"],
        state=ReservationState(data["state"]),
        ready=bool(data.get("ready", False)),
        server=_identity(data.get("server")),
        launcher=_identity(data.get("launcher")),
        emulator=_identity(data.get("emulator")),
        serial=data.get("serial"),
        recovery_digest=data.get("recovery_digest"),
    )


def _identity(data: dict[str, Any] | None) -> ProcessIdentity | None:
    if data is None:
        return None
    return ProcessIdentity(**data)
