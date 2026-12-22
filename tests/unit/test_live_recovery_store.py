"""Persistence tests for exact, restart-safe owned recovery claims."""

from __future__ import annotations

import json
from pathlib import Path

from recovery_store_fakes import recovery_binding, recovery_request

from screenshot_tool.live_ownership import LiveOwner
from screenshot_tool.live_recovery_store import (
    RecoveryBinding,
    RecoveryReadStatus,
    RecoveryStore,
)
from screenshot_tool.live_recovery_types import ObligationStatus, ShutdownFailure
from screenshot_tool.process_tree import ProcessIdentity


def test_begin_persists_exact_request_before_effects_and_retry_matches(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    binding = recovery_binding(folder)
    store = RecoveryStore(folder)

    result = store.begin(binding)

    assert result.status is RecoveryReadStatus.MATCH
    assert result.record is not None
    assert result.record.request == binding.request
    assert result.record.request_digest == binding.digest
    assert result.record.progress.uninstall_package is ObligationStatus.PENDING
    assert result.record.progress.rotation is ObligationStatus.NOT_REQUESTED
    assert result.record.progress.network_enabled is ObligationStatus.NOT_REQUESTED
    assert (folder / "live-recovery.json").is_file()
    assert store.begin(binding) == result


def test_begin_refuses_changed_request_and_preserves_pending_obligations(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    store = RecoveryStore(folder)
    original = store.begin(recovery_binding(folder))
    changed = store.begin(recovery_binding(folder, package="com.example.other"))

    assert original.status is RecoveryReadStatus.MATCH
    assert changed.status is RecoveryReadStatus.MISMATCH
    assert changed.record == original.record
    assert store.read().record.request.restoration.uninstall_package == "com.example.validation"


def test_binding_digest_changes_with_owner_generation_folder_or_avd(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    base = recovery_binding(folder)
    variants = [
        RecoveryBinding(LiveOwner("owner-b"), base.expected_generation, folder, base.request),
        RecoveryBinding(base.owner, "generation-b", folder, base.request),
        RecoveryBinding(base.owner, base.expected_generation, tmp_path / "other", base.request),
        RecoveryBinding(base.owner, base.expected_generation, folder, recovery_request().model_copy(update={"avd": "Pixel_9_Demos"})),
    ]

    assert len({base.digest, *(variant.digest for variant in variants)}) == 5


def test_corrupt_sidecar_is_distinguished_from_missing_and_never_replaced(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    sidecar = folder / "live-recovery.json"
    sidecar.write_text("{broken", encoding="utf-8")
    store = RecoveryStore(folder)

    read = store.read()
    begin = store.begin(recovery_binding(folder))

    assert read.status is RecoveryReadStatus.CORRUPT
    assert begin.status is RecoveryReadStatus.CORRUPT
    assert sidecar.read_text(encoding="utf-8") == "{broken"


def test_sidecar_contains_only_recovery_contract_and_resource_evidence(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    store = RecoveryStore(folder)
    record = store.begin(recovery_binding(folder)).record
    assert record is not None
    data = json.loads((folder / "live-recovery.json").read_text(encoding="utf-8"))

    assert set(data) == {
        "schema_version",
        "owner",
        "expected_generation",
        "folder",
        "request",
        "request_digest",
        "progress",
        "server",
        "emulator",
        "recovery_emulator",
        "serial",
        "recovery_serial",
        "completion_receipt",
        "restoration_flushed",
        "shutdown_failure",
    }
    assert "secret" not in json.dumps(data).lower()


def test_legacy_sidecar_defaults_new_shutdown_fields_and_current_sidecar_round_trips(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    binding = recovery_binding(folder)
    store = RecoveryStore(folder)
    store.begin(binding)
    sidecar = folder / "live-recovery.json"
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    payload.pop("restoration_flushed")
    payload.pop("shutdown_failure")
    sidecar.write_text(json.dumps(payload), encoding="utf-8")

    legacy = store.read()

    assert legacy.record is not None
    assert legacy.record.restoration_flushed is False
    assert legacy.record.shutdown_failure is None
    completed_progress = legacy.record.progress.model_copy(
        update={"uninstall_package": ObligationStatus.DONE}
    )
    saved = store.save_progress(
        binding,
        completed_progress,
        restoration_flushed=True,
        shutdown_failure=ShutdownFailure.DEVICE_OFFLINE,
    )
    assert saved.record is not None
    assert saved.record.restoration_flushed is True
    assert saved.record.shutdown_failure is ShutdownFailure.DEVICE_OFFLINE
    assert store.read().record == saved.record
    assert store.save_progress(
        binding, completed_progress, restoration_flushed=False
    ).status is RecoveryReadStatus.MISMATCH


def test_sidecar_rejects_unknown_shutdown_failure(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    store = RecoveryStore(folder)
    store.begin(recovery_binding(folder))
    sidecar = folder / "live-recovery.json"
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    payload["shutdown_failure"] = "private-device-error"
    sidecar.write_text(json.dumps(payload), encoding="utf-8")

    assert store.read().status is RecoveryReadStatus.CORRUPT


def test_recovery_launch_identity_is_persisted_without_replacing_original(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    binding = recovery_binding(folder)
    store = RecoveryStore(folder)
    started = store.begin(binding).record
    assert started is not None
    original = ProcessIdentity(101, 10.0, "Pixel_9_Isolated")
    recovered = ProcessIdentity(202, 20.0, "Pixel_9_Isolated")

    saved = store.save_progress(
        binding,
        started.progress,
        emulator=original,
        recovery_emulator=recovered,
        serial="emulator-5554",
        recovery_serial="emulator-5556",
    )

    assert saved.status is RecoveryReadStatus.MATCH
    assert saved.record is not None
    assert saved.record.emulator == original
    assert saved.record.recovery_emulator == recovered
    assert saved.record.serial == "emulator-5554"
    assert saved.record.recovery_serial == "emulator-5556"


def test_progress_is_monotonic_and_receipt_requires_all_requested_work_done(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    binding = recovery_binding(folder)
    store = RecoveryStore(folder)
    started = store.begin(binding).record
    assert started is not None

    refused = store.save_progress(
        binding,
        started.progress.model_copy(update={"uninstall_package": ObligationStatus.NOT_REQUESTED}),
    )
    assert refused.status is RecoveryReadStatus.MISMATCH
    pending = store.mark_complete(binding)
    assert pending.status is RecoveryReadStatus.MISMATCH

    done_progress = started.progress.model_copy(update={"uninstall_package": ObligationStatus.DONE})
    saved = store.save_progress(binding, done_progress)
    assert saved.status is RecoveryReadStatus.MATCH
    receipt = store.mark_complete(binding)
    assert receipt.status is RecoveryReadStatus.MATCH
    assert receipt.record is not None and receipt.record.completion_receipt

    regressed = store.save_progress(binding, started.progress)
    assert regressed.status is RecoveryReadStatus.MISMATCH


def test_matching_receipt_does_not_authorize_a_changed_request(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    binding = recovery_binding(folder)
    store = RecoveryStore(folder)
    record = store.begin(binding).record
    assert record is not None
    completed = store.save_progress(
        binding,
        record.progress.model_copy(update={"uninstall_package": ObligationStatus.DONE}),
    )
    assert completed.status is RecoveryReadStatus.MATCH
    assert store.mark_complete(binding).record.completion_receipt

    changed = store.begin(recovery_binding(folder, package="com.example.other"))

    assert changed.status is RecoveryReadStatus.MISMATCH
    assert changed.record.completion_receipt


def test_server_launcher_survives_retries_and_old_records_read_without_it(tmp_path: Path) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    binding = recovery_binding(folder)
    store = RecoveryStore(folder)
    progress = store.begin(binding).record.progress
    legacy_keys = set(json.loads((folder / "live-recovery.json").read_text(encoding="utf-8")))
    server = ProcessIdentity(200, 2.0, "screenshot_tool.live_detached")
    launcher = ProcessIdentity(100, 1.0, "screenshot_tool.live_detached")

    assert store.read().record.server_launcher is None
    assert "server_launcher" not in legacy_keys  # a record without launcher evidence keeps the old shape
    saved = store.save_progress(binding, progress, server=server, server_launcher=launcher)
    assert saved.status is RecoveryReadStatus.MATCH
    assert store.save_progress(binding, progress).record.server_launcher == launcher

    record = store.read().record
    assert (record.server, record.server_launcher) == (server, launcher)
