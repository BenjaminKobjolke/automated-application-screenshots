"""Live sessions on the iOS Simulator: exact device, Flutter on its UDID, owned shutdown."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fake_simctl import PRO_UDID, RUNTIME, FakeSimctl, device

from screenshot_tool.demo_server import DemoServer
from screenshot_tool.flutter_daemon import FlutterDaemon
from screenshot_tool.ios_simulator import SimulatorInventory
from screenshot_tool.live_app_link import LiveAppLink
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_session import LiveSession
from screenshot_tool.live_types import LiveError


def _session(tmp_path: Path, fake: FakeSimctl) -> LiveSession:
    settings = LiveSettings(
        target=LiveTarget.IOS_SIMULATOR,
        port=8767,
        project_dir=tmp_path,
        simulator="Media Pro",
        start_timeout=5,
    )
    daemon = MagicMock(spec=FlutterDaemon)
    daemon.wait_for_started.return_value = True
    daemon.output = ""
    session = LiveSession(
        settings,
        server=MagicMock(spec=DemoServer),
        daemon=daemon,
        simulators=SimulatorInventory(fake),
    )
    session.app_link = MagicMock(spec=LiveAppLink)
    return session


def _shutdowns(fake: FakeSimctl) -> list[list[str]]:
    return [call for call in fake.calls if call[0] == "shutdown"]


def test_start_runs_flutter_on_the_exact_simulator_udid(tmp_path: Path):
    fake = FakeSimctl()
    session = _session(tmp_path, fake)

    assert session.start() == PRO_UDID
    session.daemon.start.assert_called_once_with(PRO_UDID)
    assert session.simulator is not None and session.simulator.udid == PRO_UDID


def test_stop_shuts_down_a_simulator_this_session_booted(tmp_path: Path):
    fake = FakeSimctl()
    session = _session(tmp_path, fake)
    session.start()

    session.stop()

    assert _shutdowns(fake) == [["shutdown", PRO_UDID]]
    assert session.simulator is None


def test_stop_leaves_an_already_booted_simulator_running(tmp_path: Path):
    fake = FakeSimctl({RUNTIME: [device(PRO_UDID, "Media Pro", state="Booted")]})
    session = _session(tmp_path, fake)
    session.start()

    session.stop()

    assert _shutdowns(fake) == []


def test_failed_start_shuts_down_the_simulator_it_booted(tmp_path: Path):
    fake = FakeSimctl()
    session = _session(tmp_path, fake)
    session.daemon.start.side_effect = OSError("flutter missing")

    with pytest.raises(LiveError, match="live start failed"):
        session.start()

    assert _shutdowns(fake) == [["shutdown", PRO_UDID]]


def test_ambiguous_simulator_name_refuses_before_any_boot(tmp_path: Path):
    fake = FakeSimctl(
        {RUNTIME: [device(PRO_UDID, "Media Pro"), device("0000-SECOND", "Media Pro")]}
    )
    session = _session(tmp_path, fake)

    with pytest.raises(LiveError, match="2 simulators are named"):
        session.start()

    assert not [call for call in fake.calls if call[0] in ("boot", "shutdown")]
    session.daemon.start.assert_not_called()
