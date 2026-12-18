"""Opening, resuming and judging a store-media run.

A run is bound to one profile file, one app build and one capture environment (see
``ios_media_environment``): a resume with any of them changed is refused, so an export
never mixes captures of two builds, profiles, tool revisions or display settings. Failures are
recorded as ``<locale>/<slot>/<scene>: reason`` (``*`` for a whole device), without
machine paths, and a resume clears only the failures it retries.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .ios_media_environment import check_same
from .ios_media_profile import MediaProfile
from .ios_media_run import (
    CAPTURES_DIR,
    RunRecord,
    capture_path,
    file_sha256,
    load_run,
    new_run_id,
    run_dir,
    save_run,
    utc_now,
)
from .live_types import LiveError

ANY_LOCALE = "*"
# Temporary siblings the tool itself writes next to captures (see ios_app_session and
# ios_simulator_device); a killed run can leave them behind.
_TEMPORARY = re.compile(r"^\..+\.(?:checking|partial)\.png$")


def profile_sha256(profile: MediaProfile) -> str:
    """Hash of the profile file, so a resume cannot mix captures of two profiles."""
    return hashlib.sha256(profile.source.read_bytes()).hexdigest()


def check_scope(profile: MediaProfile, slots: Sequence[str], locales: Sequence[str]) -> None:
    """Refuse filters that name no slot or locale of the profile (a typo is not success)."""
    unknown = [slot for slot in slots if slot not in {d.slot for d in profile.devices}]
    unknown += [
        locale for locale in locales if locale not in {x.store_locale for x in profile.locales}
    ]
    if unknown:
        raise LiveError(f"not in the profile: {', '.join(unknown)}")


def open_run(
    profile: MediaProfile,
    output_root: Path,
    app_build: str,
    resume_run_id: str | None,
    scope: tuple[Sequence[str], Sequence[str]],
    environment: dict[str, Any],
) -> tuple[Path, RunRecord]:
    """Create a run, or reopen ``resume_run_id`` for the same profile, build and environment."""
    digest = profile_sha256(profile)
    if resume_run_id is None:
        directory = run_dir(output_root, new_run_id())
        directory.mkdir(parents=True, exist_ok=False)
        record = RunRecord(
            directory.name, digest, profile.version, utc_now(), app_build, environment=environment
        )
    else:
        directory = run_dir(output_root, resume_run_id)
        record = load_run(directory)
        if record.profile_sha256 != digest:
            raise LiveError("the profile changed since this run started; start a new run")
        if record.app_build != app_build:
            raise LiveError(
                f"the app was rebuilt since this run started ({record.app_build} -> "
                f"{app_build}); start a new run"
            )
        check_same(record.environment, environment, "the capture environment")
        slots, locales = scope
        record.failures = [f for f in record.failures if not _in_scope(f, slots, locales)]
        record.finished_at = None
        remove_temporaries(directory)
    save_run(directory, record)
    return directory, record


def missing_shots(profile: MediaProfile, directory: Path, record: RunRecord) -> list[str]:
    """Every ``locale/slot/scene`` of the profile without an intact capture."""
    return [
        f"{locale.store_locale}/{device.slot}/{scene.name}"
        for device in profile.devices
        for locale in profile.locales
        for scene in profile.scenes
        if not shot_intact(directory, record, locale.store_locale, device.slot, scene.name)
    ]


def shot_intact(directory: Path, record: RunRecord, locale: str, slot: str, scene: str) -> bool:
    """Whether one shot has a receipt and its file still has the recorded hash."""
    receipt = record.receipt(locale, slot, scene)
    path = capture_path(directory, locale, slot, scene)
    return receipt is not None and path.is_file() and file_sha256(path) == receipt.sha256


def remove_temporaries(directory: Path) -> None:
    """Delete only the tool's own leftover temporary captures."""
    captures = directory / CAPTURES_DIR
    if captures.is_dir():
        for path in captures.rglob(".*.png"):
            if path.is_file() and _TEMPORARY.match(path.name):
                path.unlink()


def failure(
    where: str, error: BaseException, directory: Path, profile: MediaProfile | None = None
) -> str:
    """A failure line without machine paths (run, app bundle, profile folder and home)."""
    text = str(error)
    paths = [(directory, "<run>")]
    if profile is not None:
        paths += [(profile.app_bundle, "<app>"), (profile.source.parent, "<profile>")]
    paths.append((Path.home(), "~"))
    forms = {(str(p), label) for path, label in paths for p in (path, path.resolve())}
    # Longest first: "/tmp/x" must not be replaced inside "/private/tmp/x".
    for form, label in sorted(forms, key=lambda item: -len(item[0])):
        text = text.replace(form, label)
    return f"{where}: {text}"


def _in_scope(entry: str, slots: Sequence[str], locales: Sequence[str]) -> bool:
    parts = entry.split(":", 1)[0].split("/")
    if len(parts) < 2:
        return not slots and not locales
    locale, slot = parts[0], parts[1]
    slot_hit = not slots or slot in slots
    locale_hit = not locales or locale in locales or locale == ANY_LOCALE
    return slot_hit and locale_hit
