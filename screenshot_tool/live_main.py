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
from .live_main_validation import validate_args as _validate_args
from .live_owned_stop_dispatch import dispatch_owned_stop
from .live_ownership import OWNER_ENV, read_generation_from_environment
from .live_recovery_cli import recover_owned_cli
from .live_session import LiveSession
from .live_status import owned_status


def validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Preserve the live main module's argument-validation entry point."""
    _validate_args(parser, args)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Add interactive and one-shot live commands to the screenshot parser."""
    parser.add_argument(
        "--live",
        action="store_true",
        help="Keep a Flutter app running and accept JSON-lines live commands",
    )
    parser.add_argument("--live-start", metavar="FOLDER", help="Start a detached live session")
    parser.add_argument(
        "--owned-start-request",
        metavar="REQUEST.json",
        help="Versioned original-attempt request that makes an owned start replayable",
    )
    parser.add_argument(
        "--live-owned-start-result",
        metavar="FOLDER",
        help="Replay stored owned-start evidence for --owned-start-request without launching",
    )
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
    parser.add_argument(
        "--live-retire-legacy-owned",
        metavar="FOLDER",
        help="Retire the one authorized legacy owned session's stale metadata (no config, no stop)",
    )
    parser.add_argument("--retirement-request", metavar="REQUEST.json")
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
            args.live_owned_start_result,
            args.live_retire_legacy_owned,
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
        if settings.target is LiveTarget.IOS_SIMULATOR and settings.simulator is None:
            parser.error("--target ios_simulator requires live.simulator in the config")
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
    if args.live_owned_start_result is not None:
        from .live_acquisition_cli import replay_owned_start

        return replay_owned_start(args.live_owned_start_result, args.owned_start_request)
    if args.live_retire_legacy_owned is not None:
        from .live_legacy_retirement_cli import retire_legacy_cli

        return retire_legacy_cli(args.live_retire_legacy_owned, args.retirement_request)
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
        request = None
        if args.owned_start_request:
            from .live_acquisition_cli import EXIT_REFUSED, read_request

            request = read_request(args.owned_start_request)
            if request is None:
                return EXIT_REFUSED
        return live_detached.start(args.live_start, settings, owned_request=request)
    AppLogger.info("Starting live screenshot session")
    log_dir = Path(args.live_log_dir) if args.live_log_dir else None
    return LiveCLI(
        LiveSession(settings, log_dir=log_dir),
        sys.stdin if stdin is None else stdin,
        sys.stdout if stdout is None else stdout,
    ).run()
