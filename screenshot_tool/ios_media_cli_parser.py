"""``screenshot-ios-media``: plan, capture, check, review and export iOS store screenshots.

Commands never upload, publish or approve anything. ``run`` captures, validates and
writes the review gallery; ``export`` is a separate step after the owner's review.
``record`` writes a local walkthrough video (raw footage, preview, web variants).
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from .ios_media_deadline import DEFAULT_MINUTES
from .ios_media_profile import ProfileError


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

def _overrides(values: Sequence[str]) -> dict[str, str]:
    overrides = {}
    for value in values:
        slot, separator, name = value.partition("=")
        if not all((separator, slot, name)):
            raise ProfileError(f"--simulator expects SLOT=NAME, got {value!r}")
        overrides[slot] = name
    return overrides

