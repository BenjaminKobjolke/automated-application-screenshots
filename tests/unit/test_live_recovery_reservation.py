"""Reservation claim, fencing and release tests for owned recovery."""

from __future__ import annotations

from pathlib import Path

import pytest
from recovery_store_fakes import recovery_binding

from screenshot_tool.emulator_claim import RegistryGuard
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_recovery_store import RecoveryReadStatus, RecoveryStore
from screenshot_tool.live_recovery_types import ObligationStatus
from screenshot_tool.live_reservations import ReservationState, ReservationStore
from screenshot_tool.live_types import LiveError


def test_readable_error_requires_exact_reservation_and_owner_evidence(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    reservation = store.acquire("Pixel_9_Isolated", "owner-a", "generation-a", folder)
    assert reservation is not None
    assert store.update("Pixel_9_Isolated", "generation-a", state=ReservationState.ERROR, ready=False)
    assert OwnedSession("owner-a", "generation-a", "Pixel_9_Isolated", folder).create_owner_record()
    binding = recovery_binding(folder)
    recovery = RecoveryStore(folder)
    assert recovery.begin(binding).status is RecoveryReadStatus.MATCH

    assert store.claim_recovery(binding)
    assert store.claim_recovery(binding)
    assert not store.update("Pixel_9_Isolated", "generation-a", state=ReservationState.READY, ready=True)
    assert not store.release("Pixel_9_Isolated", "generation-a")
    current = store.held_avd("Pixel_9_Isolated")
    assert current is not None
    assert current.state is ReservationState.STOPPING
    assert current.ready is False
    assert current.recovery_digest == binding.digest
    assert store.fail_recovery(binding)
    failed = store.held_avd("Pixel_9_Isolated")
    assert failed is not None
    assert failed.state is ReservationState.ERROR
    assert failed.ready is False
    assert failed.recovery_digest == binding.digest
    assert not store.update("Pixel_9_Isolated", "generation-a", state=ReservationState.READY)
    assert not store.release("Pixel_9_Isolated", "generation-a")
    assert store.claim_recovery(binding)
    with pytest.raises(LiveError):
        RegistryGuard(store).require_available("Pixel_9_Isolated")
    assert store.update_recovery(
        binding,
        server=None,
        emulator=None,
        serial="emulator-5554",
    )
    started = recovery.begin(binding).record
    assert started is not None
    completed_progress = started.progress.model_copy(
        update={"uninstall_package": ObligationStatus.DONE}
    )
    assert recovery.save_progress(binding, completed_progress).status is RecoveryReadStatus.MATCH
    assert not store.finalize_recovery(binding, recovery_store=recovery)
    assert recovery.mark_complete(binding).record.completion_receipt
    assert store.finalize_recovery(binding, recovery_store=recovery)
    assert store.held_avd("Pixel_9_Isolated") is None


def test_corrupt_reservation_and_conflicting_owner_marker_refuse_without_mutation(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    store = ReservationStore(tmp_path / "reservations")
    path = store.reservation_path("Pixel_9_Isolated")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    before = path.read_bytes()
    assert RecoveryStore(folder).begin(recovery_binding(folder)).status is RecoveryReadStatus.MATCH

    assert not store.claim_recovery(recovery_binding(folder))
    assert path.read_bytes() == before

    other_store = ReservationStore(tmp_path / "other-reservations")
    assert other_store.acquire("Pixel_9_Isolated", "owner-a", "generation-a", folder)
    assert OwnedSession("owner-b", "generation-a", "Pixel_9_Isolated", folder).create_owner_record()
    assert RecoveryStore(folder).begin(recovery_binding(folder)).status is RecoveryReadStatus.MATCH
    reservation_path = other_store.reservation_path("Pixel_9_Isolated")
    reservation_before = reservation_path.read_bytes()
    owner_before = (folder / "live-owner.json").read_bytes()
    assert not other_store.claim_recovery(recovery_binding(folder))
    assert reservation_path.read_bytes() == reservation_before
    assert (folder / "live-owner.json").read_bytes() == owner_before


def test_missing_generation_or_owner_evidence_refuses(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    store = ReservationStore(tmp_path / "reservations")
    assert store.acquire("Pixel_9_Isolated", "owner-a", "generation-a", folder)
    assert store.update("Pixel_9_Isolated", "generation-a", state=ReservationState.ERROR, ready=False)
    assert RecoveryStore(folder).begin(recovery_binding(folder)).status is RecoveryReadStatus.MATCH

    assert not store.claim_recovery(recovery_binding(folder))


def test_recovery_claim_requires_persisted_request_before_fencing(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    assert store.acquire("Pixel_9_Isolated", "owner-a", "generation-a", folder)
    assert store.update("Pixel_9_Isolated", "generation-a", state=ReservationState.ERROR, ready=False)
    assert OwnedSession("owner-a", "generation-a", "Pixel_9_Isolated", folder).create_owner_record()
    path = store.reservation_path("Pixel_9_Isolated")
    before = path.read_bytes()

    assert not store.claim_recovery(recovery_binding(folder))
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("reservation_owner", "reservation_generation", "reservation_folder"),
    [
        ("owner-b", "generation-a", "expected"),
        ("owner-a", "generation-b", "expected"),
        ("owner-a", "generation-a", "other"),
    ],
)
def test_recovery_claim_requires_exact_reservation_identity(
    tmp_path: Path,
    reservation_owner: str,
    reservation_generation: str,
    reservation_folder: str,
) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    store = ReservationStore(tmp_path / "reservations")
    actual_folder = folder if reservation_folder == "expected" else tmp_path / "other"
    assert store.acquire(
        "Pixel_9_Isolated", reservation_owner, reservation_generation, actual_folder
    )
    assert store.update("Pixel_9_Isolated", reservation_generation, state=ReservationState.ERROR, ready=False)
    assert OwnedSession("owner-a", "generation-a", "Pixel_9_Isolated", folder).create_owner_record()
    assert RecoveryStore(folder).begin(recovery_binding(folder)).status is RecoveryReadStatus.MATCH
    reservation_path = store.reservation_path("Pixel_9_Isolated")
    before = reservation_path.read_bytes()

    assert not store.claim_recovery(recovery_binding(folder))
    assert reservation_path.read_bytes() == before
