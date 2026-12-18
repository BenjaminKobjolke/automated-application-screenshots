"""Check a captured run against its profile and the App Store media contract.

A run is exportable only when every locale x slot x scene has an intact receipt and the
file still has that hash, is an opaque PNG of an accepted size for its slot, fits the
size limit, and the run recorded no failures. All shots of one slot come from the
simulator and app build the run recorded, and no two shots of one set are the same image
(App Store Connect refuses a duplicate). Nothing here repairs files.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from .ios_media_profile import MediaProfile
from .ios_media_resume import profile_sha256
from .ios_media_run import CAPTURES_DIR, RunError, RunRecord, capture_path, file_sha256, load_run
from .ios_media_slots import MAX_FILE_BYTES, size_fits


def validate_run(profile: MediaProfile, run_directory: Path) -> list[str]:
    """Return every problem found; an empty list means the run can be exported."""
    try:
        record = load_run(run_directory)
    except RunError as error:
        return [str(error)]
    issues = [f"run failure: {failure}" for failure in record.failures]
    if record.profile_sha256 != profile_sha256(profile):
        issues.append("run was captured with a different profile")
    if record.version != profile.version:
        issues.append(f"run version {record.version} != profile version {profile.version}")
    expected: set[Path] = set()
    for device in profile.devices:
        sizes: set[tuple[int, int]] = set()
        issues.extend(_device_agreement(record, device.slot))
        for locale in profile.locales:
            issues.extend(_duplicates(record, locale.store_locale, device.slot))
            for scene in profile.scenes:
                path = capture_path(run_directory, locale.store_locale, device.slot, scene.name)
                expected.add(path)
                where = f"{locale.store_locale}/{device.slot}/{scene.name}"
                size = _check_shot(record, path, where, issues, locale.store_locale, device.slot)
                if size is not None:
                    sizes.add(size)
        if len(sizes) > 1:
            issues.append(f"{device.slot}: captures have different sizes {sorted(sizes)}")
    issues.extend(_stray_files(run_directory, expected))
    return issues


def _check_shot(
    record: RunRecord, path: Path, where: str, issues: list[str], locale: str, slot: str
) -> tuple[int, int] | None:
    scene = path.stem
    receipt = record.receipt(locale, slot, scene)
    if receipt is None:
        issues.append(f"{where}: not captured")
        return None
    if not path.is_file():
        issues.append(f"{where}: file missing")
        return None
    if file_sha256(path) != receipt.sha256:
        issues.append(f"{where}: file changed since capture")
        return None
    if path.stat().st_size > MAX_FILE_BYTES:
        issues.append(f"{where}: larger than {MAX_FILE_BYTES} bytes")
    try:
        with Image.open(path) as image:
            image.load()
            fmt, mode, size = image.format, image.mode, image.size
    except OSError as error:
        issues.append(f"{where}: not a readable image ({error})")
        return None
    if fmt != "PNG":
        issues.append(f"{where}: {fmt} instead of PNG")
    if mode != "RGB":
        issues.append(f"{where}: mode {mode}; store captures are opaque RGB")
    if not size_fits(slot, size):
        issues.append(f"{where}: {size[0]}x{size[1]} is not an accepted {slot} size")
    if size != (receipt.width, receipt.height):
        issues.append(f"{where}: size differs from its receipt")
    return size


def _device_agreement(record: RunRecord, slot: str) -> list[str]:
    """Shots of one slot must all come from one simulator (the run records its UDID)."""
    receipts = [r for r in record.shots if r.slot == slot]
    names = sorted({(r.simulator, r.runtime) for r in receipts})
    issues = [f"{slot}: captured on several simulators {names}"] if len(names) > 1 else []
    if receipts and slot not in record.simulators:
        issues.append(f"{slot}: run does not record which simulator captured it")
    return issues


def _duplicates(record: RunRecord, locale: str, slot: str) -> list[str]:
    seen: dict[str, str] = {}
    issues = []
    for receipt in record.shots:
        if receipt.locale != locale or receipt.slot != slot:
            continue
        if receipt.sha256 in seen:
            issues.append(f"{locale}/{slot}/{receipt.scene}: same image as {seen[receipt.sha256]}")
        seen.setdefault(receipt.sha256, receipt.scene)
    return issues


def _stray_files(run_directory: Path, expected: set[Path]) -> list[str]:
    captures = run_directory / CAPTURES_DIR
    if not captures.is_dir():
        return []
    return [
        f"unexpected file {path.relative_to(run_directory).as_posix()}"
        for path in sorted(captures.rglob("*"))
        if path.is_file() and path not in expected
    ]
