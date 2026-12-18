"""Automated Screenshot Tool for Multi-Language Windows Applications.

The package root exports the desktop capture classes lazily (PEP 562): importing any
``screenshot_tool.<module>`` must not load the Windows-only UI stack, so portable paths
(network demos, live Flutter sessions, iOS Simulator media) import on macOS too.
"""

from importlib import import_module
from typing import Any

_EXPORTS = {
    "AppLogger": ".app_logger",
    "DropdownAutomation": ".automation",
    "DropdownReader": ".dropdown_reader",
    "ScreenshotCLI": ".cli",
    "Settings": ".config",
    "WindowCapture": ".capture",
    "WindowFinder": ".window_finder",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(module, __name__), name)
