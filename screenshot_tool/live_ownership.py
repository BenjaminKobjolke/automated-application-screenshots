"""Validated shared-session owner values and durable folder ownership records."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

OWNER_ENV = "TICKETS_SHARED_DRIVER_OWNER"
GENERATION_ENV = "TICKETS_SHARED_DRIVER_GENERATION"
RESERVATION_DIR_ENV = "SCREENSHOT_TOOL_RESERVATION_DIR"
OWNER_RECORD_NAME = "live-owner.json"
EXIT_REFUSED = 4
STATUS_SCHEMA_VERSION = 1
REASON_INVALID_OWNER = "invalid_owner"
REASON_AVD_REQUIRED = "avd_required"
REASON_RESERVED = "reserved"
REASON_OCCUPIED = "occupied"
REASON_FOLDER_IN_USE = "folder_in_use"
REASON_NOT_OWNER = "not_owner"
REASON_STALE_GENERATION = "stale_generation"
REASON_NOT_OWNED_SESSION = "not_owned_session"
OWNER_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,128}\Z", re.ASCII)
GENERATION_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,128}\Z", re.ASCII)


@dataclass(frozen=True)
class LiveOwner:
    """A caller identity that is safe to persist and compare."""

    value: str

    def __post_init__(self) -> None:
        if not OWNER_PATTERN.fullmatch(self.value):
            raise ValueError("owner must contain 1-128 ASCII letters, digits, '.', '_' or '-'")

    @classmethod
    def parse(cls, value: str) -> LiveOwner:
        """Validate an explicit owner value."""
        return cls(value)

    @classmethod
    def from_environment(cls) -> LiveOwner | None:
        """Read the opt-in owner, using None for ordinary mode."""
        value = os.environ.get(OWNER_ENV, "")
        if value == "":
            return None
        return cls.parse(value)


def read_generation_from_environment() -> str | None:
    """Read the optional caller-supplied generation without treating empty as absent."""
    if GENERATION_ENV not in os.environ:
        return None
    return os.environ[GENERATION_ENV]


def validate_generation(value: str) -> str:
    """Validate an opaque generation before it crosses the owned-stop CLI boundary."""
    if not GENERATION_PATTERN.fullmatch(value):
        raise ValueError("generation must contain 1-128 ASCII letters, digits, '.', '_' or '-'")
    return value


@dataclass(frozen=True)
class OwnedSession:
    """Owner and generation metadata written before session side effects begin."""

    owner: str
    generation: str
    avd: str
    folder: Path

    def __post_init__(self) -> None:
        LiveOwner.parse(self.owner)
        if not self.generation or not self.avd:
            raise ValueError("generation and AVD must be non-empty")

    def create_owner_record(self) -> bool:
        """Create the ownership marker without replacing a prior session marker."""
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / OWNER_RECORD_NAME
        data = {
            "owner": self.owner,
            "generation": self.generation,
            "avd": self.avd,
            "folder": str(self.folder.resolve()),
        }
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return False
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(data, handle, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return True

    def matches(self, *, owner: str, generation: str, avd: str, folder: Path) -> bool:
        """Compare every persisted ownership field with the requested session."""
        return (
            self.owner == owner
            and self.generation == generation
            and self.avd == avd
            and self.folder.resolve() == folder.resolve()
        )

    @classmethod
    def read_owner_record(cls, folder: Path) -> OwnedSession | None:
        """Read a complete valid record; malformed or partial records are absent."""
        try:
            data = json.loads((folder / OWNER_RECORD_NAME).read_text(encoding="utf-8"))
            owner = LiveOwner.parse(data["owner"]).value
            generation = data["generation"]
            avd = data["avd"]
            recorded_folder = Path(data["folder"])
            if not all(isinstance(item, str) and item for item in (generation, avd)):
                return None
            if recorded_folder.resolve() != folder.resolve():
                return None
            return cls(owner, generation, avd, recorded_folder)
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            return None
