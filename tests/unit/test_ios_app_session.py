"""Native scene capture on the simulator, checked against the connector's own frame."""

from pathlib import Path

import pytest
from fake_ios_app import FakeIosApp
from fake_simctl import PRO_UDID, FakeSimctl

from screenshot_tool.demo_server import DemoServer
from screenshot_tool.ios_app_session import AppLaunch, IosAppSession, SceneRequest
from screenshot_tool.ios_simulator import SimulatorInventory
from screenshot_tool.ios_simulator_device import SimulatorDeviceControl
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_session_ios import capture_ios_shot, open_simulator
from screenshot_tool.live_types import LiveError, ShotRequest

BUNDLE = "de.example.app"


@pytest.fixture
def started(tmp_path: Path):
    fake = FakeSimctl()
    server = DemoServer()
    app = FakeIosApp(server.port)
    fake.handlers["launch"] = lambda call: (
        app.start() and 0,
        f"{BUNDLE}: {__import__('os').getpid()}",
        "",
    )
    device = SimulatorDeviceControl(SimulatorInventory(fake).resolve("Media Pro"), fake)
    session = IosAppSession(device, server)
    session.start(
        AppLaunch(
            tmp_path / "Runner.app",
            BUNDLE,
            ("-AppleLanguages", "(de)"),
            {"keep_session": "true"},
            connect_timeout=10,
        )
    )
    yield fake, app, session
    session.stop()
    server.close()


def test_start_reinstalls_then_launches_with_locale_and_resets(started):
    fake, app, _session = started
    steps = [call[0] for call in fake.calls if call[0] != "list"]
    assert steps == ["terminate", "uninstall", "install", "launch"]
    assert fake.calls[-1][-2:] == ["-AppleLanguages", "(de)"]
    assert app.commands[0] == {"command": "reset", "settings": {"keep_session": "true"}}


def test_capture_navigates_checks_text_and_saves_native_frame(started, tmp_path: Path):
    _fake, app, session = started
    capture = session.capture(
        SceneRequest("home", "home", expected_text=("Morning walk",)), tmp_path / "out" / "home.png"
    )
    assert capture.path.is_file()
    assert capture.agreement.matches
    assert capture.matched_text == ("Morning walk",)
    assert [c["command"] for c in app.commands[1:]] == ["navigate", "read_text", "screenshot"]
    assert app.commands[1]["settings"] == {"keep_session": "true"}


def test_missing_expected_text_fails_before_any_capture(started, tmp_path: Path):
    _fake, _app, session = started
    target = tmp_path / "home.png"
    with pytest.raises(LiveError, match="does not show expected text"):
        session.capture(SceneRequest("home", "home", expected_text=("Morgenspaziergang",)), target)
    assert not target.exists()


def test_native_frame_that_differs_from_app_frame_is_rejected(started, tmp_path: Path):
    _fake, app, session = started
    app.frame_color = (250, 250, 250)  # e.g. a permission sheet covers the native display
    target = tmp_path / "home.png"
    with pytest.raises(LiveError, match="does not show the app frame"):
        session.capture(SceneRequest("home", "home"), target)
    assert not target.exists()


def test_screens_lists_registered_names(started):
    _fake, _app, session = started
    assert session.screens() == ("home", "habit_edit")


def test_live_ios_shot_sends_app_settings_and_saves_native_frame(started, tmp_path: Path):
    _fake, app, session = started
    settings = _live_settings(tmp_path)
    request = ShotRequest(screen="home", out=tmp_path / "live" / "home.png")
    path = capture_ios_shot(session._require_link(), session.device, request, settings)
    assert path.is_file()
    navigate = app.commands[1]
    assert navigate["command"] == "navigate"
    assert navigate["settings"] == {"keep_session": "true"}


def test_live_ios_shot_refuses_full_length_capture(started, tmp_path: Path):
    _fake, app, session = started
    request = ShotRequest(screen="home", out=tmp_path / "home.png", full=True)
    with pytest.raises(LiveError, match="not available on ios_simulator"):
        capture_ios_shot(session._require_link(), session.device, request, _live_settings(tmp_path))
    assert len(app.commands) == 1  # only the start reset


def test_open_simulator_resolves_exactly_and_reports_ownership(tmp_path: Path):
    fake = FakeSimctl()
    control, booted_here = open_simulator(_live_settings(tmp_path), SimulatorInventory(fake))
    assert control.udid == PRO_UDID
    assert booted_here is True
    assert ["boot", PRO_UDID] in fake.calls


def _live_settings(tmp_path: Path) -> LiveSettings:
    return LiveSettings(
        target=LiveTarget.IOS_SIMULATOR,
        port=8767,
        project_dir=tmp_path,
        simulator="Media Pro",
        app_settings={"keep_session": "true"},
    )


def test_rejected_capture_keeps_the_previous_good_file(started, tmp_path: Path):
    _fake, app, session = started
    target = tmp_path / "home.png"
    target.write_bytes(b"previous good capture")
    app.frame_color = (250, 250, 250)
    with pytest.raises(LiveError, match="does not show the app frame"):
        session.capture(SceneRequest("home", "home"), target)
    assert target.read_bytes() == b"previous good capture"
    assert [p.name for p in tmp_path.iterdir()] == ["home.png"]
