"""``screenshot-ios-media``: plan, capture, check, review and export iOS store screenshots.

Commands never upload, publish or approve anything. ``run`` captures, validates and
writes the review gallery; ``export`` is a separate step after the owner's review.
``record`` writes a local walkthrough video (raw footage, preview, web variants).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from .app_logger import AppLogger
from .ios_media_app_preview import check_app_preview
from .ios_media_candidate import verify_export
from .ios_media_capture import CaptureResult, MediaBatch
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


def build_parser() -> argparse.ArgumentParser:
    """Arguments for every subcommand."""
    parser = argparse.ArgumentParser(prog="screenshot-ios-media", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("doctor", "read-only checks of tools, simulators, app bundle and port"),
        ("plan", "list the shots a run will capture"),
        ("capture", "capture into a new run, or resume one"),
        ("run", "capture, validate and write the review gallery"),
        ("validate", "check a run against the profile and media contract"),
        ("review", "write the run's review gallery"),
        ("export", "write the updater media folder from a validated run"),
        ("verify", "check an export against the run's reviewed captures; print mediaDigest"),
        ("record", "record a walkthrough video of every scene for one slot and locale"),
        ("check-preview", "check a video file against Apple's App Preview rules for a slot"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("--profile", type=Path, required=True)
        command.add_argument(
            "--simulator",
            action="append",
            default=[],
            metavar="SLOT=NAME",
            help="use another dedicated simulator (exact name or UDID) for a slot",
        )
        command.add_argument("--app-bundle", type=Path, help="override the profile's app bundle")
        if name in DEFAULT_MINUTES:
            command.add_argument(
                "--deadline-minutes",
                type=float,
                help=f"stop and clean up after this long (default {DEFAULT_MINUTES[name]:g})",
            )
        if name == "record":
            command.add_argument("--out", type=Path, required=True, help="output root")
            command.add_argument("--slot", required=True)
            command.add_argument("--locale", required=True)
            command.add_argument("--dwell", type=float, default=3.0, help="seconds per scene")
            command.add_argument(
                "--app-preview",
                action="store_true",
                help="record the profile's app_preview interaction as an App Preview candidate",
            )
        if name == "check-preview":
            command.add_argument("--file", type=Path, required=True)
            command.add_argument("--slot", required=True)
        if name in ("capture", "run"):
            command.add_argument("--out", type=Path, required=True, help="output root")
            command.add_argument("--resume", metavar="RUN_ID")
            command.add_argument("--slot", action="append", default=[])
            command.add_argument("--locale", action="append", default=[])
        if name in ("validate", "review", "export", "verify"):
            command.add_argument("--run", type=Path, required=True, help="run directory")
        if name == "verify":
            command.add_argument("--export", type=Path, required=True, help="export root")
        if name == "export":
            command.add_argument("--export", type=Path, required=True, help="export root")
            command.add_argument("--replace", action="store_true")
    return parser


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


def _overrides(values: Sequence[str]) -> dict[str, str]:
    overrides = {}
    for value in values:
        slot, separator, name = value.partition("=")
        if not separator or not slot or not name:
            raise ProfileError(f"--simulator expects SLOT=NAME, got {value!r}")
        overrides[slot] = name
    return overrides


if __name__ == "__main__":
    sys.exit(main())
