"""Shared test setup: keep FancyZones untouched and scope Win32-only modules to Windows."""

import sys

import pytest

from screenshot_tool import fancyzones

# These modules exercise the Win32 desktop stack (ctypes.windll, pywinauto, keyboard), which
# does not exist on other hosts. Listed by name so a new test can never be skipped by accident;
# everything else, including the network, live and iOS paths, must collect everywhere.
WIN32_ONLY_TEST_MODULES = (
    "integration/test_idle_alert_cleanup.py",
    "unit/test_main_idle_alert.py",
    "unit/test_capture_save.py",
    "unit/test_capture_window.py",
    "unit/test_desktop_stills.py",
    "unit/test_desktop_stills_export.py",
    "unit/test_idle_guard.py",
    "unit/test_min_capture_size_capture.py",
    "unit/test_window_finder.py",
)

collect_ignore = [] if sys.platform == "win32" else list(WIN32_ONLY_TEST_MODULES)


def pytest_collection_modifyitems(items):
    """Windows-only checks are reported as not run elsewhere, never counted as passing."""
    if sys.platform == "win32":
        return
    reason = "Windows-only behaviour: not run on this platform (unverified here)"
    for item in items:
        if item.get_closest_marker("windows"):
            item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(autouse=True)
def disable_fancyzones_process_lookup(monkeypatch):
    """Unit tests never discover a real FancyZones process."""
    monkeypatch.setattr(fancyzones, "_running", list)


@pytest.fixture
def pretend_windows_host(monkeypatch):
    """Let tests drive the desktop-launch workflow with its Win32 parts faked on any host."""
    monkeypatch.setattr("screenshot_tool.platform_support.is_windows", lambda: True)
