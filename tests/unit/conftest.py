"""Keep machine-wide emulator reservations isolated in unit tests."""

import os

import pytest


def pytest_collection_modifyitems(items):
    """Windows-only checks are reported as not run elsewhere, never counted as passing."""
    if os.name == "nt":
        return
    reason = "Windows-only behaviour: not run on this platform (unverified here)"
    for item in items:
        if item.get_closest_marker("windows"):
            item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(autouse=True)
def isolate_emulator_reservations(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Point default emulator claims at a fresh directory for each unit test."""
    monkeypatch.setenv("SCREENSHOT_TOOL_RESERVATION_DIR", str(tmp_path / "reservations"))


@pytest.fixture(autouse=True)
def isolate_simulator_locks(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Keep media simulator locks out of the real lock directory."""
    monkeypatch.setenv("SCREENSHOT_TOOL_SIMULATOR_LOCKS", str(tmp_path / "simulator-locks"))


@pytest.fixture
def stub_android_sdk(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Deterministic SDK program lookup for tests whose device actions are all doubles."""
    from android_fakes import install_stub_sdk

    return install_stub_sdk(monkeypatch, tmp_path)
