"""Opt-in owned start that keeps replayable acquisition evidence for one original attempt.

Intent and the selected upstream generation are saved under the lifecycle fence before any
reservation, owner marker or process exists. A lost reply, failed output write or interrupted
parent therefore leaves evidence that replay reports, and a retry of the same attempt never
launches a second generation.
"""

from __future__ import annotations

import io
import json
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from screenshot_tool import live_owned_start
from screenshot_tool.live_acquisition_records import REASON_EVIDENCE_UNAVAILABLE, public_reason
from screenshot_tool.live_acquisition_store import (
    AcquisitionStore,
    FencedAttempt,
)
from screenshot_tool.live_acquisition_types import (
    OPERATION_OWNED_START,
    AcquisitionBinding,
    AcquisitionRecord,
    AcquisitionState,
    CleanupScope,
    OwnedStartRequest,
    acquisition_envelope,
)
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_ownership import (
    OWNER_RECORD_NAME,
    REASON_AVD_REQUIRED,
    REASON_FOLDER_IN_USE,
    REASON_RESERVED,
    LiveOwner,
    OwnedSession,
)
from screenshot_tool.live_reservations import AvdReservation, ReservationStore

REASON_ATTEMPT_ALREADY_STARTED = "attempt_already_started"
REASON_GENERATION_FENCED = "generation_fenced"
REASON_RESERVATION_WRITE_FAILED = "reservation_write_failed"
REASON_OWNER_WRITE_FAILED = "owner_record_write_failed"
EXIT_READY = 0
EXIT_FAILED = 1
EXIT_REFUSED = 4
_MAX_SERIAL_LENGTH = 128


@dataclass(frozen=True)
class OwnedStartContext:
    """Everything one opt-in start needs; the folder is already canonical."""

    directory: Path
    settings: LiveSettings
    owner: LiveOwner
    reservations: ReservationStore
    request: OwnedStartRequest

    @property
    def acquisitions(self) -> AcquisitionStore:
        return AcquisitionStore.for_reservations(self.reservations)

    @property
    def avd(self) -> str:
        return self.request.expected_avd


@dataclass(frozen=True)
class _Claim:
    """Result of the fenced claim; no reason means the generation may be launched."""

    record: AcquisitionRecord
    reason: str | None = None
    exit_code: int = EXIT_REFUSED


def start_with_receipt(context: OwnedStartContext, output: TextIO | None) -> int:
    """Claim, launch and settle one original attempt, replying with its acquisition envelope."""
    try:
        claim = _claim(context)
    except (ValueError, OSError, RuntimeError) as error:
        code = EXIT_REFUSED if isinstance(error, ValueError) else EXIT_FAILED
        return _reply(context, {"ok": False, "reason": public_reason(error)}, None, output, code)
    if claim.reason is not None:
        return _reply(context, {"ok": False, "reason": claim.reason}, claim.record, output, claim.exit_code)
    return _launch(context, claim.record, output)


def _claim(context: OwnedStartContext) -> _Claim:
    context.directory.mkdir(parents=True, exist_ok=True)
    owner = context.owner.value
    binding = AcquisitionBinding.for_folder(owner, context.request, context.directory)
    with context.acquisitions.fence(context.reservations, owner, context.request.attempt_id) as attempt:
        record = attempt.begin(binding, secrets.token_hex(24))
        if record.state is not AcquisitionState.INTENT:
            return _Claim(record, REASON_ATTEMPT_ALREADY_STARTED)
        return _acquire(context, attempt, record.upstream_generation)


def _acquire(context: OwnedStartContext, attempt: FencedAttempt, generation: str) -> _Claim:
    """Take the reservation and owner marker, recording only what is proven."""
    held = context.reservations.held_avd(context.avd)
    if held is not None and held.generation == generation:
        # An interrupted earlier claim already reserved this generation: report, never relaunch.
        return _Claim(attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED), REASON_ATTEMPT_ALREADY_STARTED)
    settings = context.settings
    if settings.target is not LiveTarget.ANDROID_EMULATOR or settings.avd != context.avd:
        return _Claim(attempt.record(AcquisitionState.NO_ACQUISITION), REASON_AVD_REQUIRED)
    if live_owned_start.folder_in_use(context.directory):
        return _Claim(attempt.record(AcquisitionState.NO_ACQUISITION), REASON_FOLDER_IN_USE)
    try:
        reserved = context.reservations.acquire(context.avd, context.owner.value, generation, context.directory)
    except OSError:
        # A partially written reservation stays occupied, so the effect is unresolved.
        unresolved = attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED)
        return _Claim(unresolved, REASON_RESERVATION_WRITE_FAILED, EXIT_FAILED)
    if reserved is None:
        return _Claim(attempt.record(AcquisitionState.NO_ACQUISITION), REASON_RESERVED)
    return _claim_owner_record(context, attempt, generation)


def _claim_owner_record(context: OwnedStartContext, attempt: FencedAttempt, generation: str) -> _Claim:
    owned = OwnedSession(context.owner.value, generation, context.avd, context.directory)
    try:
        created: bool | None = owned.create_owner_record()
    except OSError:
        created = None
    if created:
        return _Claim(attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED))
    released = context.reservations.release(context.avd, generation)
    marker_gone = created is False or not (context.directory / OWNER_RECORD_NAME).exists()
    state = AcquisitionState.NO_ACQUISITION if released and marker_gone else AcquisitionState.ACQUIRED_UNRESOLVED
    if created is False:
        return _Claim(attempt.record(state), REASON_FOLDER_IN_USE)
    return _Claim(attempt.record(state), REASON_OWNER_WRITE_FAILED, EXIT_FAILED)


def _launch(context: OwnedStartContext, record: AcquisitionRecord, output: TextIO | None) -> int:
    owned = OwnedSession(context.owner.value, record.upstream_generation, context.avd, context.directory)
    buffer = io.StringIO()
    code = live_owned_start.launch_claimed(owned, context.settings, context.owner, context.reservations, buffer)
    response: dict[str, object] = json.loads(buffer.getvalue())
    settled, code = _settle(context, record, response, code)
    return _reply(context, response, settled, output, code)


def _settle(
    context: OwnedStartContext, launched: AcquisitionRecord, response: dict[str, object], code: int
) -> tuple[AcquisitionRecord, int]:
    """Record the launch outcome; anything unproven stays acquired and unresolved."""
    generation = launched.upstream_generation
    try:
        with context.acquisitions.fence(
            context.reservations, context.owner.value, context.request.attempt_id
        ) as attempt:
            held = context.reservations.held_avd(context.avd)
            ours = held if held is not None and held.generation == generation else None
            if code == EXIT_READY:
                return _settle_ready(attempt, ours, generation, response)
            if ours is None and _cleanup_stopped(response):
                return attempt.confirm_release(generation, CleanupScope.UPSTREAM), code
            serial = None if ours is None else ours.serial
            return attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED, serial=serial), code
    except (ValueError, OSError, RuntimeError):
        # The pre-launch record already says acquired and unresolved, which stays true.
        response["evidence_error"] = REASON_EVIDENCE_UNAVAILABLE
        return launched, code


def _settle_ready(
    attempt: FencedAttempt, held: AvdReservation | None, generation: str, response: dict[str, object]
) -> tuple[AcquisitionRecord, int]:
    if held is None or not held.is_active(generation):
        # Cleanup or recovery fenced the generation after the server answered: never report ready.
        response.clear()
        response.update(ok=False, reason=REASON_GENERATION_FENCED)
        return attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED), EXIT_FAILED
    serial = held.serial or _reply_serial(response)
    return attempt.record(AcquisitionState.ACQUIRED_UNRESOLVED, serial=serial), EXIT_READY


def _reply_serial(response: dict[str, object]) -> str | None:
    device = response.get("device")
    if isinstance(device, str) and 0 < len(device) <= _MAX_SERIAL_LENGTH:
        return device
    return None


def _cleanup_stopped(response: dict[str, object]) -> bool:
    """Only a completed stop proves upstream release; a generic no-op never does."""
    cleanup = response.get("cleanup")
    return isinstance(cleanup, dict) and cleanup.get("ok") is True and cleanup.get("action") == "stopped"


def _reply(
    context: OwnedStartContext,
    response: dict[str, object],
    record: AcquisitionRecord | None,
    output: TextIO | None,
    code: int,
) -> int:
    response["acquisition"] = acquisition_envelope(
        OPERATION_OWNED_START, context.owner.value, context.request, record
    )
    return live_owned_start.write_response(response, output, code)
