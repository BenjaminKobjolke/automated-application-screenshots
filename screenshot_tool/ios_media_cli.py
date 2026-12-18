"""``screenshot-ios-media``: plan, capture, check, review and export iOS store screenshots.

Commands never upload, publish or approve anything. ``run`` captures, validates and
writes the review gallery; ``export`` is a separate step after the owner's review.
``record`` writes a local walkthrough video (raw footage, preview, web variants).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from .app_logger import AppLogger
from .ios_media_capture import MediaBatch
from .ios_media_doctor import run_doctor
from .ios_media_export import ExportError, export_run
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
EXIT_PROBLEMS = 1
EXIT_USAGE = 2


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
        ("record", "record a walkthrough video of every scene for one slot and locale"),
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
        if name == "record":
            command.add_argument("--out", type=Path, required=True, help="output root")
            command.add_argument("--slot", required=True)
            command.add_argument("--locale", required=True)
            command.add_argument("--dwell", type=float, default=3.0, help="seconds per scene")
        if name in ("capture", "run"):
            command.add_argument("--out", type=Path, required=True, help="output root")
            command.add_argument("--resume", metavar="RUN_ID")
            command.add_argument("--slot", action="append", default=[])
            command.add_argument("--locale", action="append", default=[])
        if name in ("validate", "review", "export"):
            command.add_argument("--run", type=Path, required=True, help="run directory")
        if name == "export":
            command.add_argument("--export", type=Path, required=True, help="export root")
            command.add_argument("--replace", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = build_parser().parse_args(argv)
    try:
        profile = load_profile(args.profile, _overrides(args.simulator), args.app_bundle)
        return _dispatch(args, profile)
    except (ProfileError, RunError, ExportError, SimulatorError, LiveError, VideoError) as error:
        AppLogger.error(str(error))
        return EXIT_PROBLEMS if not isinstance(error, ProfileError) else EXIT_USAGE


def _dispatch(args: argparse.Namespace, profile: MediaProfile) -> int:
    if args.command == "doctor":
        return _doctor(profile)
    if args.command == "plan":
        return _plan(profile)
    if args.command in ("capture", "run"):
        result = MediaBatch(profile, SimulatorInventory()).capture(
            args.out, args.resume, args.slot, args.locale
        )
        AppLogger.info(f"run {result.record.run_id}: {len(result.record.shots)} capture(s)")
        for failure in result.record.failures:
            AppLogger.error(failure)
        if result.missing:
            AppLogger.warning(f"{len(result.missing)} shot(s) still missing; resume with --resume")
        if args.command == "capture":
            return EXIT_OK if result.complete else EXIT_PROBLEMS
        return _check_and_review(profile, result.run_directory)
    if args.command == "record":
        video = Walkthrough(profile, SimulatorInventory()).record(
            args.out, args.slot, args.locale, args.dwell
        )
        AppLogger.info(f"video written to {video.folder} (receipt {video.receipt.name})")
        return EXIT_OK
    if args.command in ("validate", "review"):
        return _check_and_review(profile, args.run, write=args.command == "review")
    exported = export_run(profile, args.run, args.export, args.replace)
    AppLogger.info(f"exported {exported.sets_file}")
    if exported.replaced is not None:
        AppLogger.info(f"previous export kept at {exported.replaced}")
    return EXIT_OK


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
