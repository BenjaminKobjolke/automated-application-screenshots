"""Shared state files and call logging for the Android integration-test SDK fake."""

from __future__ import annotations

import json
import os
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def _state() -> Path:
    return Path(os.environ["FAKE_ANDROID_STATE"])


def _read_json(path: Path, default: object) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _log(message: str) -> None:
    lock_path = _state() / "calls.lock"
    with lock_path.open("r+b") as lock:
        if os.name == "nt":
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            with (_state() / "calls.log").open("a", encoding="utf-8") as stream:
                stream.write(message + "\n")
                stream.flush()
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
