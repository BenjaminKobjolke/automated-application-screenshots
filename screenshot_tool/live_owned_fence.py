"""Select and fence the reservations one owned cleanup may stop."""

from __future__ import annotations

from pathlib import Path

from screenshot_tool.live_ownership import LiveOwner, OwnedSession
from screenshot_tool.live_reservations import AvdReservation, ReservationState, ReservationStore


def fence_reservations(store: ReservationStore, owned: list[AvdReservation]) -> list[AvdReservation] | None:
    """Mark every reservation stopping and re-read it; None when any changed meanwhile."""
    for reservation in owned:
        if not store.update(
            reservation.avd,
            reservation.generation,
            state=ReservationState.STOPPING,
            ready=False,
        ):
            return None
    return _reload_fenced(store, owned)


def reservations_for_folder(
    store: ReservationStore,
    folder: Path,
    owner: LiveOwner,
    record: OwnedSession | None,
    expected_generation: str | None,
) -> list[AvdReservation]:
    """Find this owner's reservations by both their folder and record generation."""
    if record is not None and (
        record.owner != owner.value
        or (expected_generation is not None and record.generation != expected_generation)
    ):
        return []
    target_folder = str(folder.resolve())
    matches = [
        reservation
        for reservation in store.list()
        if reservation.owner == owner.value
        and (expected_generation is None or reservation.generation == expected_generation)
        and reservation.folder
        and _same_folder(reservation.folder, target_folder)
    ]
    return matches


def _reload_fenced(
    store: ReservationStore, owned: list[AvdReservation]
) -> list[AvdReservation] | None:
    """Re-read fenced reservations so identities recorded before fencing are stopped too."""
    reloaded: list[AvdReservation] = []
    for reservation in owned:
        current = store.held_avd(reservation.avd)
        if current is None or current.generation != reservation.generation:
            return None
        reloaded.append(current)
    return reloaded


def same_holder(current: AvdReservation, fenced: AvdReservation) -> bool:
    """Whether the held reservation is still the fenced generation, owner and server."""
    return (
        current.generation == fenced.generation
        and current.owner == fenced.owner
        and current.server == fenced.server
    )


def _same_folder(first: str, second: str) -> bool:
    try:
        return Path(first).resolve() == Path(second).resolve()
    except OSError:
        return False
