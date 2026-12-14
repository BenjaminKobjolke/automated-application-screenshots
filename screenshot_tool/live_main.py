"""Argument handling and dispatch for live screenshot commands."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from .app_logger import AppLogger
from .live_cli import LiveCLI
from .live_config import LiveSettings, LiveTarget
from .live_owned_stop_dispatch import dispatch_owned_stop
from .live_ownership import OWNER_ENV, read_generation_from_environment
from .live_recovery_cli import recover_owned_cli
from .live_session import LiveSession
from .live_status import owned_status


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Add interactive and one-shot live commands to the screenshot parser."""
    parser.add_argument(
        "--live",
        action="store_true",
        help="Keep a Flutter app running and accept JSON-lines live commands",
    )
    parser.add_argument("--live-start", metavar="FOLDER", help="Start a detached live session")
    parser.add_argument(
        "--live-send",
        metavar=("FOLDER", "JSON"),
        nargs=2,
        help="Send one JSON live command to a detached session",
    )
    parser.add_argument("--live-stop", metavar="FOLDER", help="Stop a detached live session")
    parser.add_argument(
        "--live-stop-owned", metavar="FOLDER", help="Safely stop only this caller's owned session"
    )
    parser.add_argument(
        "--live-recover-owned", metavar="FOLDER", help="Safely recover this caller's errored owned session"
    )
    parser.add_argument("--expected-generation", metavar="GENERATION")
    parser.add_argument("--restore-request", metavar="REQUEST.json")
    parser.add_argument(
        "--live-status",
        metavar="[FOLDER]",
        nargs="?",
        const=True,
        help="Print credential-free ownership status, optionally for FOLDER",
    )
    parser.add_argument(
        "--target",
        choices=[target.value for target in LiveTarget],
        help="Override the live config target",
    )
    parser.add_argument("--live-device", metavar="NAME", help="Use the named live.devices AVD")
    parser.add_argument(
        "--live-log-dir",
        metavar="FOLDER",
        help="Keep emulator.log and logcat.txt of an Android --live session in FOLDER",
    )
    parser.add_argument(
        "--skip-idle-check",
        action="store_true",
        help="Start without checking whether someone is using the PC",
    )


def validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Reject incompatible screenshot and live command combinations."""
    one_shot_modes = [
        args.live_start is not None,
        args.live_send is not None,
        args.live_stop is not None,
        args.live_stop_owned is not None,
        args.live_recover_owned is not None,
        args.live_status is not None,
    ]
    if sum(one_shot_modes) > 1:
        parser.error(
            "--live-start, --live-send, --live-stop, --live-stop-owned, "
            "--live-recover-owned and --live-status "
            "cannot be combined"
        )
    if args.live and any(one_shot_modes):
        parser.error("--live cannot be combined with a detached live command")
    if args.live_start is not None and not args.config:
        parser.error("--live-start requires --config")
    _validate_owned_args(parser, args)
    _validate_live_options(parser, args)


def _validate_owned_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Reject owned stop/recovery inputs given without their command."""
    if args.live_recover_owned is not None:
        if not args.expected_generation or not args.restore_request:
            parser.error("--live-recover-owned requires --expected-generation and --restore-request")
    elif args.restore_request is not None and args.live_stop_owned is None:
        parser.error("--restore-request requires --live-stop-owned or --live-recover-owned")
    owned_command_given = args.live_stop_owned is not None or args.live_recover_owned is not None
    if args.expected_generation is not None and not owned_command_given:
        parser.error("--expected-generation requires --live-stop-owned or --live-recover-owned")


def _validate_live_options(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Reject live-only options without a live command and live commands mixed with other modes."""
    if args.target and not (args.live or args.live_start):
        parser.error("--target requires --live or --live-start")
    if args.live_device and not (args.live or args.live_start):
        parser.error("--live-device requires --live or --live-start")
    if args.live_log_dir and not args.live:
        parser.error(
            "--live-log-dir requires --live "
            "(detached sessions log to their session folder)"
        )
    if args.live and (args.demo or args.compose or args.list or args.start_from):
        parser.error("--live cannot be combined with --demo, --compose, --list or --start-from")
    if args.live_start is not None and (args.demo or args.compose or args.list or args.start_from):
        parser.error(
            "--live-start cannot be combined with --demo, --compose, --list or --start-from"
        )


def is_one_shot(args: argparse.Namespace) -> bool:
    """Return whether the selected command is a detached-session call."""
    return any(
        value is not None
        for value in (
            args.live_send,
            args.live_stop,
            args.live_stop_owned,
            args.live_recover_owned,
            args.live_status,
        )
    )


def resolve_settings(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    configured: LiveSettings | None,
) -> LiveSettings | None:
    """Resolve and validate settings for interactive or detached live startup."""
    if not args.live and args.live_start is None:
        return None
    if configured is None:
        parser.error("live mode requires a config with a live section")
    settings = configured
    if args.target:
        settings = replace(settings, target=LiveTarget(args.target))
    if args.live_device:
        if settings.target is not LiveTarget.ANDROID_EMULATOR:
            parser.error("--live-device requires the android_emulator target")
        if args.live_device not in settings.devices:
            configured_devices = ", ".join(sorted(settings.devices)) or "none"
            parser.error(
                f"--live-device {args.live_device!r} is not in live.devices "
                f"(configured: {configured_devices})"
            )
        settings = replace(settings, avd=settings.devices[args.live_device])
    return settings


def dispatch_one_shot(args: argparse.Namespace) -> int:
    """Run a detached-session call before the ordinary config and idle checks."""
    from . import live_detached

    if args.live_send is not None:
        folder, request = args.live_send
        return live_detached.send(folder, request)
    if args.live_stop is not None:
        return live_detached.stop(args.live_stop)
    if args.live_stop_owned is not None:
        result = dispatch_owned_stop(
            args.live_stop_owned,
            _owner_from_environment(),
            args.expected_generation,
            args.restore_request,
            environment_generation=read_generation_from_environment(),
        )
        print(json.dumps(result.to_data(), separators=(",", ":")))
        return result.exit_code
    if args.live_recover_owned is not None:
        return recover_owned_cli(
            args.live_recover_owned,
            args.expected_generation,
            args.restore_request,
        )
    if args.live_status is not None:
        folder = None if args.live_status is True else args.live_status
        print(json.dumps(owned_status(folder), separators=(",", ":")))
        return 0
    raise ValueError("no detached live command was selected")


def _owner_from_environment() -> str | None:
    """Read the shared owner once at the CLI boundary for owned cleanup."""
    return os.environ.get(OWNER_ENV)


def run_live(
    args: argparse.Namespace,
    settings: LiveSettings,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Start live mode or serve a detached session."""
    if args.live_start is not None:
        from . import live_detached

        return live_detached.start(args.live_start, settings)
    AppLogger.info("Starting live screenshot session")
    log_dir = Path(args.live_log_dir) if args.live_log_dir else None
    return LiveCLI(
        LiveSession(settings, log_dir=log_dir),
        sys.stdin if stdin is None else stdin,
        sys.stdout if stdout is None else stdout,
    ).run()
