#!/usr/bin/env python3
"""
Automated Screenshot Tool for Multi-Language Windows Applications

Captures screenshots of a target application in all its supported languages
by automatically cycling through its language dropdown. The target app is
defined by a JSON config file (default: config/keyboard-layout-watcher.json).

Also records animated demos (GIF/MP4 + stills) of apps implementing the
automation-demo contract (docs/AUTOMATION_INTERFACE.md).

Usage:
    uv run screenshot-tool              # Capture all languages
    uv run screenshot-tool --list       # List supported languages
    uv run screenshot-tool --start-from de  # Start from German
    uv run screenshot-tool --delay 0.5  # Custom delay between captures
    uv run screenshot-tool --config config/other-app.json  # Other target app
    uv run screenshot-tool --config config/ax-suite.local.json  # Capture configured web pages
    uv run screenshot-tool --config config/app.json --demo 1    # Record demo 1
    uv run screenshot-tool --config config/app.json --demo all  # Record all demos
    uv run screenshot-tool --config config/app.json --compose   # Build the artifacts
    uv run screenshot-tool --config config/app.json --demo all --compose  # Both
"""

import argparse
import io
import sys
from dataclasses import replace
from pathlib import Path
from types import ModuleType

from . import config, live_main
from .app_logger import AppLogger
from .config_listing import list_config
from .live_config import LiveSettings
from .main_parser import build_parser
from .platform_support import is_windows, windows_only_error
from .web_config import WebDevice

# The idle guard drives Win32 windows; other hosts have no desktop session to guard.
idle_guard: ModuleType | None
if is_windows():
    from . import idle_guard
else:
    idle_guard = None


def setup_utf8_console() -> None:
    """Configure console for UTF-8 output on Windows."""
    if sys.platform == "win32":
        # Set console output to UTF-8
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")


def main() -> int:
    """Main entry point.

    Returns:
        Exit code (0 for success, non-zero for errors)
    """
    setup_utf8_console()
    parser = build_parser()
    args = parser.parse_args()

    live_main.validate_args(parser, args)
    if live_main.is_one_shot(args):
        return live_main.dispatch_one_shot(args)
    if (args.demo or args.compose) and (args.list or args.start_from):
        parser.error("--demo/--compose cannot be combined with --list or --start-from")
    if args.stills_only and (not args.demo or args.compose):
        parser.error("--stills-only requires --demo and cannot be combined with --compose")
    if args.device == WebDevice.MOBILE.value and (
        args.live or args.live_start or args.demo or args.compose or args.list
    ):
        parser.error("--device mobile cannot be combined with --live, --demo, --compose or --list")
    if args.full_page and (args.live or args.live_start or args.demo or args.compose or args.list):
        parser.error("--full-page cannot be combined with --live, --demo, --compose or --list")

    if args.config:
        config.load_config(args.config)
    _apply_demo_overrides(args)

    if args.device == WebDevice.MOBILE.value and config.settings.web is None:
        parser.error("--device mobile requires a config with a web section")
    if args.full_page and config.settings.web is None:
        parser.error("--full-page requires a config with a web section")

    live_settings = live_main.resolve_settings(args, parser, config.settings.live)

    if args.live or args.live_start:
        AppLogger.configure(stream=sys.stderr)

    return _run_with_idle_alerts(args, live_settings)


def _run_with_idle_alerts(args: argparse.Namespace, live_settings: LiveSettings | None) -> int:
    """Run the command between the start warning and the end alert of the idle guard."""
    guard = _idle_guard()
    if guard is None:
        return _run(args, live_settings)
    shows = guard.shows_windows(
        list_mode=args.list,
        demo=bool(args.demo),
        compose=bool(args.compose),
        live=args.live or args.live_start is not None,
        live_settings=live_settings,
        web_settings=config.settings.web,
        network_settings=config.settings.network,
    )
    if shows:
        guard.close_leftover_alerts()
    warned = not args.skip_idle_check and shows and guard.warn_if_active()
    try:
        return _run(args, live_settings)
    finally:
        if warned and args.live_start is None:
            guard.notify_done()


def _idle_guard() -> ModuleType | None:
    """Return the Win32 idle guard, or None on hosts without a desktop to guard."""
    return idle_guard


def _refuse(feature: str) -> int | None:
    """Log and return exit code 1 when a Windows-only feature runs elsewhere."""
    message = windows_only_error(feature)
    if message is None:
        return None
    AppLogger.error(message)
    return 1


def _run(args: argparse.Namespace, live_settings: LiveSettings | None) -> int:
    """Dispatch a parsed screenshot command to its selected workflow."""
    if args.live or args.live_start is not None:
        assert live_settings is not None
        return live_main.run_live(args, live_settings)

    if args.list:
        list_config()
        return 0

    if args.demo:
        from .demo_cli import DemoCLI

        code = DemoCLI().run(args.demo)
        # A failed recording makes the compose step build stale inputs.
        if code or not args.compose:
            return code

    if args.compose:
        from . import compose

        return compose.run(args.compose)

    if config.settings.web is not None:
        from .web_pages_cli import WebPagesCLI

        return WebPagesCLI(
            config.settings.web,
            output_dir=Path(args.output) if args.output else None,
            device=WebDevice(args.device),
            full_page=args.full_page,
        ).run(start_from=args.start_from)

    refused = _refuse("Desktop language capture")
    if refused is not None:
        return refused
    from .cli import ScreenshotCLI

    cli = ScreenshotCLI(output_dir=args.output, delay=args.delay)

    # Run automated capture
    return cli.run_automated(start_from=args.start_from)


def _apply_demo_overrides(args: argparse.Namespace) -> None:
    """Apply output and format overrides shared by demo and compose runs."""
    if args.output and (args.demo or args.compose):
        config.settings = replace(config.settings, output_dir=str(Path(args.output).resolve()))
    if args.stills_only:
        config.settings = replace(
            config.settings,
            demos=tuple(replace(demo, formats=("png",)) for demo in config.settings.demos),
        )


if __name__ == "__main__":
    sys.exit(main())
