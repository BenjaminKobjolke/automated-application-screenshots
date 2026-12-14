"""Credential-free command-line boundary for owned recovery requests."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import TextIO

from screenshot_tool.live_owned_recovery import RecoveryResult, recover_owned
from screenshot_tool.live_ownership import OWNER_ENV
from screenshot_tool.live_recovery_types import (
    RecoveryAction,
    RecoveryReason,
    RecoveryReply,
    RecoveryRequest,
)


def recover_owned_cli(
    folder: str,
    expected_generation: str,
    request_file: str,
    *,
    output: TextIO | None = None,
) -> int:
    """Read the strict request file, run recovery and write one safe JSON line."""
    try:
        request = RecoveryRequest.from_json(Path(request_file).read_bytes())
    except (OSError, ValueError):
        reply = RecoveryReply(
            ok=False,
            action=RecoveryAction.REFUSED,
            reason=RecoveryReason.INVALID_REQUEST,
            restoration_complete=False,
            released=False,
        )
        return _write(reply, 2, output)
    try:
        result: RecoveryResult = recover_owned(
            folder,
            expected_generation,
            request,
            os.environ.get(OWNER_ENV),
        )
    except Exception:
        reply = RecoveryReply(
            ok=False,
            action=RecoveryAction.FAILED,
            reason=RecoveryReason.OWNERSHIP_UNVERIFIABLE,
            restoration_complete=False,
            released=False,
        )
        return _write(reply, 1, output)
    return _write(result.reply, result.exit_code, output)


def _write(reply: RecoveryReply, exit_code: int, output: TextIO | None) -> int:
    stream = output if output is not None else sys.stdout
    stream.write(json.dumps(reply.model_dump(mode="json"), separators=(",", ":")) + "\n")
    stream.flush()
    return exit_code
