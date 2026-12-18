"""Host-platform checks for workflows that only exist on Windows.

Desktop capture drives Win32 windows (pywinauto, ctypes.windll, keyboard); those modules
cannot be imported elsewhere. Callers ask here first so a macOS run fails with a clear
message instead of an ImportError deep inside the desktop stack.
"""

import sys

WINDOWS_ONLY_MESSAGE = (
    "{feature} needs Windows (it drives desktop windows); on this host ({platform}) use a "
    "network demo, a web config or a live Flutter session instead"
)


def is_windows() -> bool:
    """Whether the desktop (Win32) workflows can run on this host."""
    return sys.platform == "win32"


def windows_only_error(feature: str) -> str | None:
    """Return the refusal message for a Windows-only feature, or None on Windows."""
    if is_windows():
        return None
    return WINDOWS_ONLY_MESSAGE.format(feature=feature, platform=sys.platform)
