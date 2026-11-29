"""Build the screenshot tool's command-line parser."""

import argparse

from . import config, live_main
from .web_config import WebDevice


def build_parser() -> argparse.ArgumentParser:
    """Create the parser used by the main command-line entry point."""
    parser = argparse.ArgumentParser(
        description="Capture screenshots of configured desktop and web applications",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  uv run screenshot-tool                    # Capture all languages
  uv run screenshot-tool --list             # Show all language codes
  uv run screenshot-tool --start-from de    # Start from German
  uv run screenshot-tool --output ./imgs    # Custom output directory
  uv run screenshot-tool --delay 0.5        # Wait 0.5s between captures
  uv run screenshot-tool --config config/other-app.json  # Other target app
  uv run screenshot-tool -c config/app.json --demo all --compose  # Record + build
  uv run screenshot-tool -c config/app.json --output ./check --demo 1 --stills-only  # Stills only, into ./check
  uv run screenshot-tool --config config/web.json --device mobile  # Capture web pages as a phone
  uv run screenshot-tool --config config/web.json --device mobile --full-page  # Whole page as a phone
        """,
    )
    parser.add_argument(
        "--config",
        "-c",
        metavar="PATH",
        help=f"App config JSON file (default: {config.DEFAULT_CONFIG_PATH})",
    )
    parser.add_argument("--output", "-o", help="Output directory (default: from config)")
    parser.add_argument(
        "--device",
        choices=[device.value for device in WebDevice],
        default=WebDevice.DESKTOP.value,
        help="Capture web pages as desktop or as an emulated phone (plain web run only)",
    )
    parser.add_argument(
        "--full-page",
        action="store_true",
        help="Capture the whole scrollable page instead of the viewport (plain web run only)",
    )
    parser.add_argument(
        "--start-from",
        "-s",
        metavar="CODE",
        help="Language code to start from (skips earlier languages)",
    )
    parser.add_argument(
        "--delay",
        "-d",
        type=float,
        help="Delay in seconds after each language change (default: from config)",
    )
    parser.add_argument(
        "--list",
        "-l",
        action="store_true",
        help="List what this config can record and build, and exit",
    )
    parser.add_argument(
        "--demo",
        metavar="ID|all",
        help="Record the given demo (or all demos) of the configured app and exit",
    )
    parser.add_argument(
        "--stills-only",
        action="store_true",
        help="With --demo: record only the stills; skip frame capture and GIF/MP4 export",
    )
    parser.add_argument(
        "--compose",
        metavar="ALL|NAME",
        nargs="?",
        const="all",
        help="Build the config's compose steps (all, or the ones whose output "
        "or type matches NAME). Combine with --demo to record and build in one run.",
    )
    live_main.add_arguments(parser)
    return parser
