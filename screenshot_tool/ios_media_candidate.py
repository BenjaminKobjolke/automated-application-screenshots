"""The producer's record of an exported candidate, and checking an export against it.

``export`` writes ``<export>/candidate-<version>.json`` next to (never inside) the strict
``media/<version>`` folder the updater reads. It binds the run, profile, app build,
capture environment, ordered sets, file hashes and the ``gr-media-digest-1`` value,
and says plainly that it is an unapproved candidate. ``verify`` re-checks an export
against the run's reviewed captures, so substituted bytes are caught by the producer
too, independently of the consumer's ``--media-digest`` check.

Digest recipe ``gr-media-digest-1`` (shared with the updater's MEDIA_CONTRACT.md): one
SHA-256 stream of ``gr-media-digest-1\\n``, then for ``sets.json`` and each listed file in
``sets.json`` order: the UTF-8 relative path, a NUL byte, the length as 8 bytes
big-endian, then the bytes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .ios_media_profile import MediaProfile
from .ios_media_run import file_sha256, load_run, utc_now

DIGEST_RECIPE = "gr-media-digest-1"
SETS_FILE = "sets.json"


def media_digest(sets_file: Path) -> str:
    """The framed digest of ``sets.json`` and every file it lists, in order."""
    root = sets_file.parent
    names = [SETS_FILE] + [
        name
        for entry in json.loads(sets_file.read_text("utf-8"))["sets"]
        for name in entry["files"]
    ]
    digest = hashlib.sha256(f"{DIGEST_RECIPE}\n".encode())
    for name in names:
        data = (root / name).read_bytes()
        digest.update(name.encode("utf-8") + b"\0" + len(data).to_bytes(8, "big") + data)
    return digest.hexdigest()


def candidate_path(export_root: Path, version: str) -> Path:
    """Where the producer record of one exported version lives."""
    return export_root / f"candidate-{version}.json"


def write_candidate(
    profile: MediaProfile, run_directory: Path, export_root: Path, sets: dict[str, Any]
) -> Path:
    """Record what was exported, from which run and under which conditions."""
    record = load_run(run_directory)
    destination = export_root / "media" / profile.version
    files = {
        name: file_sha256(destination / name) for entry in sets["sets"] for name in entry["files"]
    }
    payload = {
        "schema": 1,
        "status": "candidate: technically validated, owner approval not recorded",
        "exported_at": utc_now(),
        "run_id": record.run_id,
        "profile_sha256": record.profile_sha256,
        "app_build": record.app_build,
        "environment": record.environment,
        "devices": record.devices,
        "sets": [
            {"locale": e["locale"], "displayType": e["displayType"], "files": e["files"]}
            for e in sets["sets"]
        ],
        "files": files,
        "sets_sha256": file_sha256(destination / SETS_FILE),
        "media_digest": {"recipe": DIGEST_RECIPE, "value": media_digest(destination / SETS_FILE)},
    }
    target = candidate_path(export_root, profile.version)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


def verify_export(
    profile: MediaProfile, run_directory: Path, export_root: Path
) -> tuple[list[str], str | None]:
    """Problems of an export compared with the run's receipts, and its digest."""
    from .ios_media_export import build_sets  # local: export imports this module

    destination = export_root / "media" / profile.version
    sets_file = destination / SETS_FILE
    try:
        sets = json.loads(sets_file.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return [f"cannot read {SETS_FILE}: {error}"], None
    issues = []
    if sets != build_sets(profile):
        issues.append(f"{SETS_FILE} differs from what the profile exports (sets, order or fields)")
    record = load_run(run_directory)
    listed = set()
    absent = []
    for entry in sets.get("sets", []):
        for name in entry.get("files", []):
            listed.add(name)
            path = destination / name
            if not path.is_file():
                absent.append(name)
                issues.append(f"{name}: missing")
                continue
            scene = Path(name).stem
            receipt = record.receipt(entry.get("locale"), entry.get("displayType"), scene)
            if receipt is None:
                issues.append(f"{name}: no capture of this run")
            elif file_sha256(path) != receipt.sha256:
                issues.append(f"{name}: bytes differ from the reviewed capture")
    extra = sorted(
        p.relative_to(destination).as_posix()
        for p in destination.rglob("*")
        if p.is_file()
        and p.name != SETS_FILE
        and p.relative_to(destination).as_posix() not in listed
    )
    issues += [f"{name}: not listed in {SETS_FILE}" for name in extra]
    # The digest frames every listed file, so it exists only when all of them do.
    digest = media_digest(sets_file) if not absent else None
    candidate = candidate_path(export_root, profile.version)
    if candidate.is_file() and digest is not None:
        recorded = json.loads(candidate.read_text("utf-8")).get("media_digest", {}).get("value")
        if recorded != digest:
            issues.append(f"mediaDigest {digest} differs from the candidate record {recorded}")
    return issues, digest
