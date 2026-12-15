"""Timeout budgets and process guards for detached live sessions."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TextIO

import psutil

from .live_config import LiveSettings, LiveTarget
from .live_ownership import EXIT_REFUSED, REASON_FOLDER_IN_USE, REASON_RESERVED
from .live_reservations import ReservationStore

_RECOVERY_FILE_NAME = "live-recovery.json"
_SERVER_MODULE = "screenshot_tool.live_detached"
_ANDROID_START_STAGES = 4
_OTHER_START_STAGES = 2
_START_REPLY_MARGIN_SECONDS = 60


def start_reply_timeout(settings: LiveSettings) -> float:
    """Allow one timeout per bounded startup stage, plus the existing margin."""
    # Android adds adb serial and emulator boot waits before Flutter and app connection/reset.
    stages = (
        _ANDROID_START_STAGES
        if settings.target is LiveTarget.ANDROID_EMULATOR
        else _OTHER_START_STAGES
    )
    return float(settings.start_timeout * stages + _START_REPLY_MARGIN_SECONDS)


def shot_reply_timeout(settings: LiveSettings) -> float:
    """Allow an Android shot to reconnect, relaunch Flutter, and retry once."""
    reply_timeout = start_reply_timeout(settings)
    if settings.target is not LiveTarget.ANDROID_EMULATOR:
        return reply_timeout
    recovery_timeout = settings.start_timeout * _ANDROID_START_STAGES
    return float(reply_timeout + recovery_timeout + _START_REPLY_MARGIN_SECONDS)


def _ordinary_start_blocker(directory: Path, settings: LiveSettings) -> str | None:
    """Return the existing ownership/reservation refusal before ordinary startup."""
    if (directory / _RECOVERY_FILE_NAME).exists():
        return REASON_FOLDER_IN_USE
    if (directory / "live-owner.json").exists():
        return REASON_FOLDER_IN_USE
    if settings.avd and ReservationStore().held_avd(settings.avd) is not None:
        return REASON_RESERVED
    return None


def _is_server_process(pid: int) -> bool:
    """Only kill a pid whose command line identifies our detached server."""
    try:
        command = psutil.Process(pid).cmdline()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    return "-m" in command and _SERVER_MODULE in command and "--serve" in command


def _write_response(response: dict[str, object], output: TextIO | None, exit_code: int) -> int:
    stream = output if output is not None else sys.stdout
    stream.write(json.dumps(response, separators=(",", ":")) + "\n")
    stream.flush()
    return exit_code


def _refusal(reason: str, output: TextIO | None) -> int:
    return _write_response({"ok": False, "reason": reason}, output, EXIT_REFUSED)
