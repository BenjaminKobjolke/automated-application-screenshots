"""Keep machine-wide emulator reservations isolated in unit tests; share the retirement fixtures."""

from pathlib import Path

import pytest
from legacy_retirement_helpers import make_legacy_folder

from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_legacy_retirement import LegacyRetirementCoordinator
from screenshot_tool.live_reservations import ReservationStore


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


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return make_legacy_folder(tmp_path / "session", monkeypatch)


@pytest.fixture
def reservations(tmp_path: Path) -> ReservationStore:
    return ReservationStore(tmp_path / "reservations")


@pytest.fixture
def coordinator(reservations: ReservationStore) -> LegacyRetirementCoordinator:
    return LegacyRetirementCoordinator(reservations, AcquisitionStore.for_reservations(reservations))
