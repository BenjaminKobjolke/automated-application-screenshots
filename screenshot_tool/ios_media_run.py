"""The on-disk record of one store-media batch run.

Layout under the output root::

    runs/<run-id>/run.json                              receipts (this module)
    runs/<run-id>/captures/<locale>/<slot>/<scene>.png  native captures
    runs/<run-id>/review.html                           gallery for the owner

``run.json`` is rewritten atomically after every scene, so an interrupted run can be
resumed and a crash never leaves a receipt that points at a missing or changed file.
It holds no machine paths, account data or logs: only relative files, hashes and checks.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RUN_FILE = "run.json"
CAPTURES_DIR = "captures"
RUNS_DIR = "runs"
RUN_SCHEMA = 3  # 2: app build, simulator per slot, worst cell; 3: environment, devices


class RunError(ValueError):
    """A run record is missing, unreadable or from another profile."""


@dataclass(frozen=True)
class ShotReceipt:
    """Evidence for one saved capture."""

    locale: str
    slot: str
    scene: str
    file: str  # relative to the run directory
    sha256: str
    width: int
    height: int
    frame_difference: float
    frame_worst_cell: float
    matched_text: tuple[str, ...]
    simulator: str
    runtime: str
    captured_at: str

    @property
    def key(self) -> tuple[str, str, str]:
        """Identity of the shot within a run."""
        return (self.locale, self.slot, self.scene)


@dataclass
class RunRecord:
    """All receipts and failures of one run."""

    run_id: str
    profile_sha256: str
    version: str
    started_at: str
    app_build: str  # version, build and executable hash of the captured app
    simulators: dict[str, str] = field(default_factory=dict)  # slot -> UDID used
    # Revisions, Xcode, fixture, display settings (see ios_media_environment).
    environment: dict[str, Any] = field(default_factory=dict)
    devices: dict[str, dict[str, str]] = field(default_factory=dict)  # slot -> model facts
    # locale/slot -> outbound targets the app reported as refused (evidence, not failures)
    network_refused: dict[str, list[str]] = field(default_factory=dict)
    shots: list[ShotReceipt] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    finished_at: str | None = None

    def receipt(self, locale: str, slot: str, scene: str) -> ShotReceipt | None:
        """Return the receipt for one shot, if it was captured."""
        for shot in self.shots:
            if shot.key == (locale, slot, scene):
                return shot
        return None

    def record(self, receipt: ShotReceipt) -> None:
        """Add ``receipt``, replacing an earlier one for the same shot."""
        self.shots = [shot for shot in self.shots if shot.key != receipt.key]
        self.shots.append(receipt)


def new_run_id(now: datetime | None = None) -> str:
    """A sortable, unique run id such as ``20261218T091500Z-3fa2``."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(2)}"


def utc_now() -> str:
    """Current UTC time in ISO 8601 with seconds."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_dir(output_root: Path, run_id: str) -> Path:
    """Directory of ``run_id`` under ``output_root``."""
    unsafe_name = not run_id or "/" in run_id or "\\" in run_id or run_id.startswith(".")
    if unsafe_name:
        raise RunError(f"invalid run id {run_id!r}")
    return output_root / RUNS_DIR / run_id


def capture_path(run_directory: Path, locale: str, slot: str, scene: str) -> Path:
    """Where the capture for one shot is stored."""
    return run_directory / CAPTURES_DIR / locale / slot / f"{scene}.png"


def file_sha256(path: Path) -> str:
    """SHA-256 of ``path``."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def save_run(run_directory: Path, record: RunRecord) -> None:
    """Write ``run.json`` atomically."""
    run_directory.mkdir(parents=True, exist_ok=True)
    target = run_directory / RUN_FILE
    partial = run_directory / f".{RUN_FILE}.{secrets.token_hex(4)}.partial"
    payload = {"schema": RUN_SCHEMA, **asdict(record)}
    partial.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(partial, target)


def load_run(run_directory: Path) -> RunRecord:
    """Read ``run.json`` from ``run_directory``."""
    path = run_directory / RUN_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RunError(f"cannot read {path}: {error}") from error
    if not isinstance(data, dict) or data.get("schema") != RUN_SCHEMA:
        raise RunError(f"{path} is not a schema {RUN_SCHEMA} run record")
    try:
        return RunRecord(
            run_id=data["run_id"],
            profile_sha256=data["profile_sha256"],
            version=data["version"],
            started_at=data["started_at"],
            app_build=data["app_build"],
            simulators=dict(data["simulators"]),
            environment=dict(data["environment"]),
            devices={slot: dict(facts) for slot, facts in data["devices"].items()},
            network_refused={k: list(v) for k, v in data["network_refused"].items()},
            shots=[_receipt(item) for item in data["shots"]],
            failures=list(data["failures"]),
            finished_at=data.get("finished_at"),
        )
    except (KeyError, TypeError) as error:
        raise RunError(f"{path} is incomplete: {error}") from error


def _receipt(item: dict[str, Any]) -> ShotReceipt:
    return ShotReceipt(**{**item, "matched_text": tuple(item["matched_text"])})
