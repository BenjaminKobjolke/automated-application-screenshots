"""``screenshot-ios-media``: plan, capture, check, review and export iOS store screenshots.

Commands never upload, publish or approve anything. ``run`` captures, validates and
writes the review gallery; ``export`` is a separate step after the owner's review.
``record`` writes a local walkthrough video (raw footage, preview, web variants).
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from .app_logger import AppLogger
from .ios_media_app_preview import check_app_preview
from .ios_media_candidate import verify_export
from .ios_media_capture import CaptureResult, MediaBatch
from .ios_media_cli_parser import _overrides, build_parser
from .ios_media_deadline import DEFAULT_MINUTES, DeadlineExceeded, deadline
from .ios_media_doctor import run_doctor
from .ios_media_export import ExportError, export_run
from .ios_media_preview_recorder import AppPreviewRecorder
from .ios_media_profile import MediaProfile, ProfileError, load_profile
from .ios_media_review import write_review
from .ios_media_run import RunError
from .ios_media_slots import SLOT_SIZES
from .ios_media_validate import validate_run
from .ios_media_video import VideoError
from .ios_media_walkthrough import Walkthrough
from .ios_simulator import SimulatorError, SimulatorInventory
from .live_types import LiveError

EXIT_OK = 0
EXIT_PROBLEMS = 1  # a capture failed, validation found problems, a check did not pass
EXIT_USAGE = 2
EXIT_INCOMPLETE = 3  # this capture succeeded, but shots outside its scope are still missing



def main(argv: Sequence[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = build_parser().parse_args(argv)
    try:
        profile = load_profile(args.profile, _overrides(args.simulator), args.app_bundle)
        limit = getattr(args, "deadline_minutes", None)
        with deadline(
            limit if limit is not None else DEFAULT_MINUTES.get(args.command), args.command
        ):
            return _dispatch(args, profile)
    except (ProfileError, RunError, ExportError, SimulatorError, LiveError, VideoError) as error:
        AppLogger.error(str(error))
        return EXIT_PROBLEMS if not isinstance(error, ProfileError) else EXIT_USAGE
    except DeadlineExceeded as error:
        AppLogger.error(str(error))
        return EXIT_PROBLEMS


def _dispatch(args: argparse.Namespace, profile: MediaProfile) -> int:
    handlers: dict[str, Callable[[argparse.Namespace, MediaProfile], int]] = {
        "doctor": lambda _args, p: _doctor(p),
        "plan": lambda _args, p: _plan(p),
        "capture": _capture,
        "run": _capture,
        "record": _record,
        "validate": lambda a, p: _check_and_review(p, a.run, write=False),
        "review": lambda a, p: _check_and_review(p, a.run, write=True),
        "verify": lambda a, p: _verify(p, a.run, a.export),
        "export": _export,
        "check-preview": _check_preview,
    }
    return handlers[args.command](args, profile)


def _capture(args: argparse.Namespace, profile: MediaProfile) -> int:
    result = MediaBatch(profile, SimulatorInventory()).capture(
        args.out, args.resume, args.slot, args.locale
    )
    AppLogger.info(f"run {result.record.run_id}: {len(result.record.shots)} capture(s)")
    for failure in result.record.failures:
        AppLogger.error(failure)
    if args.command == "capture":
        return _capture_outcome(result)
    if result.missing:
        AppLogger.warning(f"{len(result.missing)} shot(s) still missing; resume with --resume")
    return _check_and_review(profile, result.run_directory)


def _record(args: argparse.Namespace, profile: MediaProfile) -> int:
    if args.app_preview:
        preview = AppPreviewRecorder(profile, SimulatorInventory()).record(
            args.out, args.slot, args.locale
        )
        for issue in preview.issues:
            AppLogger.error(issue)
        AppLogger.info(
            f"app preview candidate in {preview.folder} (receipt {preview.receipt.name})"
        )
        return EXIT_OK if not preview.issues else EXIT_PROBLEMS
    video = Walkthrough(profile, SimulatorInventory()).record(
        args.out, args.slot, args.locale, args.dwell
    )
    AppLogger.info(f"video written to {video.folder} (receipt {video.receipt.name})")
    return EXIT_OK


def _check_preview(args: argparse.Namespace, _profile: MediaProfile) -> int:
    check = check_app_preview(args.file, args.slot)
    for key, value in check.facts.items():
        AppLogger.info(f"{key}: {value}")
    for issue in check.issues:
        AppLogger.error(issue)
    AppLogger.info(
        "meets the local App Preview checks" if check.ok else f"{len(check.issues)} problem(s)"
    )
    return EXIT_OK if check.ok else EXIT_PROBLEMS


def _export(args: argparse.Namespace, profile: MediaProfile) -> int:
    exported = export_run(profile, args.run, args.export, args.replace)
    AppLogger.info(f"exported {exported.sets_file}")
    AppLogger.info(f"mediaDigest {exported.media_digest} (candidate record {exported.candidate})")
    if exported.replaced is not None:
        AppLogger.info(f"previous export kept at {exported.replaced}")
    return EXIT_OK


def _capture_outcome(result: CaptureResult) -> int:
    """Tell a failed capture apart from one that only left other shots for later."""
    run = result.record.run_id
    if result.record.failures:
        AppLogger.error(f"capture failed; fix the cause, then: capture --resume {run}")
        return EXIT_PROBLEMS
    if result.missing:
        AppLogger.warning(
            f"partial run {run}: everything requested was captured; {len(result.missing)} "
            f"shot(s) of other locales or slots are not yet taken (capture --resume {run}, "
            "or run for all of them). Exit 3 = incomplete, not an error."
        )
        return EXIT_INCOMPLETE
    return EXIT_OK


def _verify(profile: MediaProfile, run_directory: Path, export_root: Path) -> int:
    issues, digest = verify_export(profile, run_directory, export_root)
    for issue in issues:
        AppLogger.error(issue)
    if digest is not None:
        AppLogger.info(f"mediaDigest {digest}")
    AppLogger.info("export matches the run" if not issues else f"{len(issues)} problem(s)")
    return EXIT_OK if not issues else EXIT_PROBLEMS


def _check_and_review(profile: MediaProfile, run_directory: Path, write: bool = True) -> int:
    issues = validate_run(profile, run_directory)
    for issue in issues:
        AppLogger.error(issue)
    if write:
        AppLogger.info(f"review gallery: {write_review(profile, run_directory)}")
    AppLogger.info("validation passed" if not issues else f"{len(issues)} problem(s)")
    return EXIT_OK if not issues else EXIT_PROBLEMS


def _doctor(profile: MediaProfile) -> int:
    checks = run_doctor(profile, SimulatorInventory())
    for check in checks:
        log = AppLogger.info if check.ok else AppLogger.error
        log(f"[{'ok' if check.ok else 'FAIL'}] {check.name}: {check.detail}")
    return EXIT_OK if all(check.ok for check in checks) else EXIT_PROBLEMS


def _plan(profile: MediaProfile) -> int:
    total = len(profile.devices) * len(profile.locales) * len(profile.scenes)
    AppLogger.info(f"version {profile.version}: {total} capture(s)")
    for device in profile.devices:
        sizes = ", ".join(f"{w}x{h}" for w, h in SLOT_SIZES[device.slot])
        AppLogger.info(f"{device.slot} on {device.simulator!r} (accepts {sizes})")
        for locale in profile.locales:
            for scene in profile.scenes:
                text = ", ".join(scene.expected_text[locale.store_locale])
                AppLogger.info(
                    f"  {locale.store_locale}/{scene.name}: screen {scene.screen}, expects {text}"
                )
    return EXIT_OK




if __name__ == "__main__":
    sys.exit(main())
