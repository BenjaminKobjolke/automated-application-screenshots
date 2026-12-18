"""Export a validated run as the App Store updater's media folder.

Writes ``<export>/media/<version>/sets.json`` with the captures under
``<locale>/<slot>/<scene>.png`` (paths relative to sets.json, the updater's contract).
The folder is assembled in a staging sibling and renamed into place, so a consumer never
sees half an export. An existing export is kept: it is refused, or with ``replace`` moved
aside under a dated name, never deleted. The tool never uploads anything.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .ios_media_candidate import candidate_path, media_digest, write_candidate
from .ios_media_profile import MediaProfile
from .ios_media_run import capture_path, file_sha256, load_run
from .ios_media_slots import LOOKUP_VERSION, SETS_SCHEMA
from .ios_media_validate import validate_run

SETS_FILE = "sets.json"
EXPORT_RECEIPT = "export.json"


class ExportError(ValueError):
    """The run cannot be exported as it is."""


@dataclass(frozen=True)
class ExportResult:
    """Where the export was written and what it replaced."""

    sets_file: Path
    replaced: Path | None
    candidate: Path  # producer record next to the media folder (ios_media_candidate)
    media_digest: str


def export_run(
    profile: MediaProfile, run_directory: Path, export_root: Path, replace: bool = False
) -> ExportResult:
    """Validate ``run_directory`` and write its media folder under ``export_root``."""
    issues = validate_run(profile, run_directory)
    if issues:
        raise ExportError("run is not exportable:\n  " + "\n  ".join(issues))
    media_root = export_root / "media"
    destination = media_root / profile.version
    if destination.exists() and not replace:
        raise ExportError(f"{destination} exists; pass --replace to move it aside")
    record = candidate_path(export_root, profile.version)
    if record.exists() and not destination.exists():
        # Checked before anything is written, so a refused export changes nothing.
        raise ExportError(f"{record} exists without its export; move it away first")
    media_root.mkdir(parents=True, exist_ok=True)
    staging = media_root / f".{profile.version}.{secrets.token_hex(4)}.staging"
    try:
        sets = _stage(profile, run_directory, staging)
        replaced = _swap_in(staging, destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    _write_receipt(run_directory, destination, sets)
    _keep_previous(candidate_path(export_root, profile.version), replaced)
    candidate = write_candidate(profile, run_directory, export_root, sets)
    return ExportResult(
        destination / SETS_FILE, replaced, candidate, media_digest(destination / SETS_FILE)
    )


def build_sets(profile: MediaProfile) -> dict[str, object]:
    """The sets.json document for ``profile``: one replace set per locale and slot."""
    return {
        "schema": SETS_SCHEMA,
        "lookupVersion": LOOKUP_VERSION,
        "version": profile.version,
        "sets": [
            {
                "locale": locale.store_locale,
                "displayType": device.slot,
                "operation": "replace",
                "files": [
                    f"{locale.store_locale}/{device.slot}/{scene.name}.png"
                    for scene in profile.scenes
                ],
            }
            for locale in profile.locales
            for device in profile.devices
        ],
    }


def _stage(profile: MediaProfile, run_directory: Path, staging: Path) -> dict[str, object]:
    record = load_run(run_directory)
    staging.mkdir()
    for locale in profile.locales:
        for device in profile.devices:
            for scene in profile.scenes:
                source = capture_path(run_directory, locale.store_locale, device.slot, scene.name)
                target = staging / locale.store_locale / device.slot / f"{scene.name}.png"
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                receipt = record.receipt(locale.store_locale, device.slot, scene.name)
                if receipt is None or file_sha256(target) != receipt.sha256:
                    raise ExportError(f"copy of {source.name} does not match its receipt")
    sets = build_sets(profile)
    (staging / SETS_FILE).write_text(json.dumps(sets, indent=2) + "\n", encoding="utf-8")
    return sets


def _swap_in(staging: Path, destination: Path) -> Path | None:
    replaced = None
    if destination.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        replaced = destination.with_name(f"{destination.name}.replaced-{stamp}")
        os.replace(destination, replaced)
    os.replace(staging, destination)
    return replaced


def _write_receipt(run_directory: Path, destination: Path, sets: dict[str, object]) -> None:
    """Record what was exported, without machine paths."""
    files = {
        str(path.relative_to(destination).as_posix()): file_sha256(path)
        for path in sorted(destination.rglob("*"))
        if path.is_file()
    }
    receipt: dict[str, object] = {
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": sets["version"],
        "files": files,
    }
    (run_directory / EXPORT_RECEIPT).write_text(
        json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
    )


def _keep_previous(candidate: Path, replaced: Path | None) -> None:
    """A replaced export keeps its candidate record beside it."""
    if candidate.exists():
        if replaced is None:
            raise ExportError(f"{candidate} exists without its export; move it away first")
        os.replace(candidate, candidate.with_name(f"{replaced.name}.candidate.json"))
