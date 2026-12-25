"""Config-independent command-line boundary for guarded legacy owned-session retirement.

It never loads a screenshot config, starts Flutter or an emulator, runs an ordinary stop or
kills a process. It removes at most the one pinned stale provider metadata file and leaves the
folder and the App journal in place.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import TextIO

from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_legacy_retirement import LegacyRetirementCoordinator, RetirementSource
from screenshot_tool.live_legacy_retirement_receipt import RECEIPT_CONTRACT
from screenshot_tool.live_legacy_retirement_source import LegacyRetirementSource
from screenshot_tool.live_legacy_retirement_types import LegacyRetirementCommand
from screenshot_tool.live_ownership import OWNER_ENV
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.live_types import LiveError

EXIT_RETIRED = 0
EXIT_FAILED = 1
EXIT_INVALID = 2
EXIT_REFUSED = 4

REASON_INVALID_REQUEST = "invalid_request"
REASON_OWNER_MISMATCH = "owner_mismatch"
REASON_ABSENCE_UNPROVEN = "legacy_absence_unproven"
REASON_REFUSED = "legacy_refused"
REASON_FAILED = "retirement_failed"
_PUBLIC_REASONS = frozenset({
    "legacy_authorization_refused", "legacy_upstream_generation_unknown", "legacy_evidence_corrupt",
    "legacy_declaration_incomplete", "legacy_attempt_active", "legacy_ownership_conflict",
    "legacy_restoration_pending", "legacy_snapshot_ambiguous", "legacy_snapshot_changed",
    "legacy_folder_mismatch", "legacy_metadata_absent", "legacy_receipt_stale",
    "legacy_receipt_corrupt", "legacy_receipt_incomplete",
    "unreadable_folder_identity", "unsupported_folder_identity",
})

SourceFactory = Callable[[LegacyRetirementCommand, Path, ReservationStore], RetirementSource]


def retire_legacy_cli(
    folder: str,
    request_file: str,
    *,
    output: TextIO | None = None,
    reservations: ReservationStore | None = None,
    source_factory: SourceFactory = LegacyRetirementSource,
) -> int:
    """Validate the request file and owner, run guarded retirement and write one safe JSON line."""
    try:
        command = LegacyRetirementCommand.from_json(Path(request_file).read_bytes())
    except (OSError, ValueError):
        return _refusal(REASON_INVALID_REQUEST, EXIT_INVALID, output)
    if os.environ.get(OWNER_ENV) != command.request.owner:
        return _refusal(REASON_OWNER_MISMATCH, EXIT_REFUSED, output)
    store = reservations or ReservationStore()
    coordinator = LegacyRetirementCoordinator(store, AcquisitionStore.for_reservations(store))
    try:
        result = coordinator.retire(command.request, source_factory(command, Path(folder), store))
    except LiveError:
        return _refusal(REASON_ABSENCE_UNPROVEN, EXIT_REFUSED, output)
    except ValueError as error:
        reason = str(error) if str(error) in _PUBLIC_REASONS else REASON_REFUSED
        return _refusal(reason, EXIT_REFUSED, output)
    except Exception:
        return _refusal(REASON_FAILED, EXIT_FAILED, output, action="failed")
    _write({
        "ok": True,
        "schema_version": 1,
        "operation": RECEIPT_CONTRACT,
        "action": result.action,
        "reason": None,
        "receipt": asdict(result.receipt),
    }, output)
    return EXIT_RETIRED


def _refusal(reason: str, exit_code: int, output: TextIO | None, *, action: str = "refused") -> int:
    _write({
        "ok": False,
        "schema_version": 1,
        "operation": RECEIPT_CONTRACT,
        "action": action,
        "reason": reason,
    }, output)
    return exit_code


def _write(data: dict[str, object], output: TextIO | None) -> None:
    stream = output if output is not None else sys.stdout
    stream.write(json.dumps(data, separators=(",", ":")) + "\n")
    stream.flush()
