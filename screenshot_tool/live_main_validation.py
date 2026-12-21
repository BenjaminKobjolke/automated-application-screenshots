"""Validation rules for interactive and one-shot live CLI arguments."""

from __future__ import annotations

import argparse


def validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Reject incompatible screenshot and live command combinations."""
    one_shot_modes = [
        args.live_start is not None,
        args.live_send is not None,
        args.live_stop is not None,
        args.live_stop_owned is not None,
        args.live_recover_owned is not None,
        args.live_status is not None,
        args.live_owned_start_result is not None,
        args.live_retire_legacy_owned is not None,
    ]
    if sum(one_shot_modes) > 1:
        parser.error(
            "--live-start, --live-send, --live-stop, --live-stop-owned, "
            "--live-recover-owned, --live-status, --live-owned-start-result and "
            "--live-retire-legacy-owned cannot be combined"
        )
    if args.live and any(one_shot_modes):
        parser.error("--live cannot be combined with a detached live command")
    if args.live_start is not None and not args.config:
        parser.error("--live-start requires --config")
    _validate_owned_args(parser, args)
    has_start_command = args.live_start is not None or args.live_owned_start_result is not None
    if args.owned_start_request and not has_start_command:
        parser.error("--owned-start-request requires --live-start or --live-owned-start-result")
    if args.live_owned_start_result is not None and not args.owned_start_request:
        parser.error("--live-owned-start-result requires --owned-start-request")
    _validate_retirement_args(parser, args)
    _validate_live_options(parser, args)


def _validate_retirement_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Legacy retirement takes exactly its request file and never a generation or restore request."""
    if args.live_retire_legacy_owned is None:
        if args.retirement_request is not None:
            parser.error("--retirement-request requires --live-retire-legacy-owned")
        return
    if not args.retirement_request:
        parser.error("--live-retire-legacy-owned requires --retirement-request")
    if args.config or args.owned_start_request:
        parser.error("--live-retire-legacy-owned cannot be combined with --config or --owned-start-request")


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
