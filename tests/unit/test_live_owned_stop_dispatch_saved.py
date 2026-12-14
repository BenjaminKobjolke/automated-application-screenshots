"""Stop-owned dispatch tests that start from saved recovery state."""

from __future__ import annotations

from recovery_store_fakes import recovery_binding
from stop_dispatch_fakes import error_session, request_file

from screenshot_tool import live_owned_stop_dispatch as dispatch
from screenshot_tool.live_recovery_outcome import result as recovery_result
from screenshot_tool.live_recovery_store import RecoveryStore
from screenshot_tool.live_recovery_types import (
    ObligationStatus,
    RecoveryAction,
    RecoveryReason,
)
from screenshot_tool.live_reservations import ReservationState, ReservationStore


def test_bare_retry_uses_the_exact_saved_request_and_translates_receipt_to_noop(
    tmp_path, monkeypatch
):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    error_session(folder, store)
    binding = recovery_binding(folder)
    saved = RecoveryStore(folder).begin(binding)
    assert saved.record is not None
    assert store.claim_recovery(binding)
    calls = []

    def recover(*args, **kwargs):
        calls.append((args, kwargs))
        return recovery_result(
            RecoveryReason.ALREADY_RECOVERED,
            RecoveryAction.NOOP,
            0,
            binding=binding,
            progress=saved.record.progress,
            released=True,
            complete=True,
        )

    monkeypatch.setattr(dispatch, "recover_owned", recover)

    result = dispatch.dispatch_owned_stop(
        folder, "owner-a", "generation-a", None, store=store
    )

    assert calls[0][0][2] == binding.request
    assert result.exit_code == 0
    assert result.to_data() == {
        "ok": True,
        "schema_version": 1,
        "action": "noop",
        "reason": "already_recovered",
    }


def test_corrupt_saved_state_refuses_without_falling_back_to_ordinary_cleanup(tmp_path):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    error_session(folder, store)
    sidecar = folder / "live-recovery.json"
    sidecar.write_text("{broken", encoding="utf-8")
    reservation = store.reservation_path("Pixel_9_Isolated").read_bytes()

    result = dispatch.dispatch_owned_stop(
        folder, "owner-a", "generation-a", None, store=store
    )

    assert result.exit_code == 1
    assert result.reason == "ownership_unverifiable"
    assert sidecar.read_text(encoding="utf-8") == "{broken"
    assert store.reservation_path("Pixel_9_Isolated").read_bytes() == reservation


def test_saved_request_mismatch_is_refused_without_coordinator_or_mutation(tmp_path, monkeypatch):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    error_session(folder, store)
    binding = recovery_binding(folder)
    assert RecoveryStore(folder).begin(binding).record is not None
    changed_request = request_file(tmp_path / "changed.json")
    changed_request.write_text(
        changed_request.read_text(encoding="utf-8").replace(
            "com.example.app", "com.example.other"
        ),
        encoding="utf-8",
    )
    reservation = store.reservation_path("Pixel_9_Isolated").read_bytes()
    monkeypatch.setattr(
        dispatch,
        "recover_owned",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("mismatched requests must be refused before recovery")
        ),
    )

    result = dispatch.dispatch_owned_stop(
        folder, "owner-a", "generation-a", changed_request, store=store
    )

    assert result.exit_code == 1
    assert result.reason == "request_mismatch"
    assert store.reservation_path("Pixel_9_Isolated").read_bytes() == reservation


def test_cleanup_lock_contention_is_a_noop_and_never_falls_back_to_legacy_stop(
    tmp_path, monkeypatch
):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    error_session(folder, store)
    request_path = request_file(tmp_path / "request.json")
    binding = recovery_binding(folder)
    assert RecoveryStore(folder).begin(binding).record is not None
    request_path.write_text(binding.request.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(
        dispatch,
        "recover_owned",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(TimeoutError("lock busy")),
    )

    result = dispatch.dispatch_owned_stop(
        folder, "owner-a", "generation-a", request_path, store=store
    )

    assert result.exit_code == 0
    assert result.action == "noop"
    assert result.reason == "recovery_in_progress"
    assert store.held_avd("Pixel_9_Isolated").state is ReservationState.ERROR


def test_matching_receipt_reconciles_missing_reservation_but_missing_receipt_fails_closed(
    tmp_path,
):
    store = ReservationStore(tmp_path / "reservations")
    folder = tmp_path / "session"
    error_session(folder, store)
    binding = recovery_binding(folder)
    recovery_store = RecoveryStore(folder)
    record = recovery_store.begin(binding).record
    assert record is not None
    assert store.claim_recovery(binding)
    complete = record.progress.model_copy(
        update={"uninstall_package": ObligationStatus.DONE}
    )
    assert recovery_store.save_progress(binding, complete).record is not None
    assert recovery_store.mark_complete(binding).record.completion_receipt
    assert store.finalize_recovery(binding, recovery_store=recovery_store)
    (folder / "live-owner.json").unlink()

    receipt = dispatch.dispatch_owned_stop(
        folder, "owner-a", "generation-a", None, store=store
    )

    assert receipt.exit_code == 0
    assert receipt.action == "noop"
    assert receipt.reason == "already_recovered"

    missing_folder = tmp_path / "missing-receipt"
    missing_store = ReservationStore(tmp_path / "missing-reservations")
    error_session(missing_folder, missing_store)
    missing_binding = recovery_binding(missing_folder)
    missing_recovery = RecoveryStore(missing_folder)
    assert missing_recovery.begin(missing_binding).record is not None
    missing_store.reservation_path("Pixel_9_Isolated").unlink()
    (missing_folder / "live-owner.json").unlink()

    missing = dispatch.dispatch_owned_stop(
        missing_folder, "owner-a", "generation-a", None, store=missing_store
    )

    assert missing.exit_code == 1
    assert missing.reason == "ownership_unverifiable"
