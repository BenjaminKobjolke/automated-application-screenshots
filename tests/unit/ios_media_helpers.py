"""Shared fakes for iOS store-media batch tests: profile files, simctl and the app."""

from __future__ import annotations

import json
import os
import plistlib
import sys
from pathlib import Path

import pytest
from fake_ios_app import FakeIosApp
from fake_simctl import FakeSimctl

from screenshot_tool.demo_server import DemoServer
from screenshot_tool.ios_media_capture import MediaBatch
from screenshot_tool.ios_media_profile import MediaProfile, load_profile
from screenshot_tool.ios_simulator import SimulatorInventory

needs_posix_signals = pytest.mark.skipif(
    sys.platform == "win32",
    reason="needs POSIX signals and pipe polling; the iOS media tool only runs on macOS",
)

BUNDLE_ID = "de.example.app"
TEXT = {"en": ["Morning walk", "Today"], "de": ["Morgenspaziergang", "Heute"]}
# Each screen looks different, as in a real app (a set refuses two identical images).
SCREEN_COLORS = {"home": (20, 40, 60), "habit_edit": (60, 40, 20), "add_habit": (30, 90, 30)}


def profile_data(**changes: object) -> dict:
    data: dict = {
        "schema": 1,
        "app": {
            "bundle_id": BUNDLE_ID,
            "app_bundle": "build/Runner.app",
            "app_settings": {"keep_session": "true"},
            "connect_timeout": 10,
        },
        "version": "1.0.0",
        "port": 8767,
        "dedicated_simulator_prefix": "Media ",
        "locales": {
            "en-US": {"language": "en", "region": "en_US"},
            "de-DE": {"language": "de", "region": "de_DE"},
        },
        "devices": {"APP_IPHONE_61": {"simulator": "Media Pro"}},
        "scenes": [
            {
                "name": "01-home",
                "screen": "home",
                "expected_text": {"en-US": ["Morning walk"], "de-DE": ["Morgenspaziergang"]},
            },
            {
                "name": "02-habit-edit",
                "screen": "habit_edit",
                "expected_text": {"en-US": ["Today"], "de-DE": ["Heute"]},
            },
        ],
    }
    data.update(changes)
    return data


def write_profile(tmp_path: Path, data: dict | None = None) -> Path:
    bundle = tmp_path / "app" / "build" / "Runner.app"
    bundle.mkdir(parents=True, exist_ok=True)
    plist = {
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleSupportedPlatforms": ["iPhoneSimulator"],
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "7",
        "CFBundleExecutable": "Runner",
    }
    (bundle / "Info.plist").write_bytes(plistlib.dumps(plist))
    if not (bundle / "Runner").exists():
        (bundle / "Runner").write_bytes(b"build 1")
    path = tmp_path / "app" / "media_profile.json"
    path.write_text(json.dumps(data or profile_data()), encoding="utf-8")
    return path


class Harness:
    """A fake simulator whose launches start a fake app answering in the launch language."""

    def __init__(self, tmp_path: Path, data: dict | None = None) -> None:
        self.profile_path = write_profile(tmp_path, data)
        self.out = tmp_path / "out"
        self.simctl = FakeSimctl()
        self.servers: list[DemoServer] = []
        self.apps: list[FakeIosApp] = []
        self.hidden: set[str] = set()  # texts the app should not show
        self.on_tap: dict[str, list[str]] = {}  # tapped text -> text shown afterwards
        self.simctl.handlers["launch"] = self._launch
        self.simctl.handlers["ui"] = self._ui

    def profile(self) -> MediaProfile:
        return load_profile(self.profile_path)

    def batch(self) -> MediaBatch:
        return MediaBatch(self.profile(), SimulatorInventory(self.simctl), self._server)

    def calls(self, name: str) -> list[list[str]]:
        return [call for call in self.simctl.calls if call[0] == name]

    def _server(self, _port: int) -> DemoServer:
        server = DemoServer()
        self.servers.append(server)
        return server

    def _launch(self, call: list[str]) -> tuple[int, str, str]:
        language = call[call.index("-AppleLanguages") + 1].strip("()")
        visible = [text for text in TEXT[language] if text not in self.hidden]
        app = FakeIosApp(
            self.servers[-1].port,
            visible_text=visible,
            screen_colors=SCREEN_COLORS,
            display=self.simctl,
            on_tap=dict(self.on_tap),
        )
        self.apps.append(app)
        app.start()
        return 0, f"{BUNDLE_ID}: {os.getpid()}\n", ""

    def _ui(self, call: list[str]) -> tuple[int, str, str]:
        if call[2] == "content_size":
            return self.simctl.answer_default(call)
        return 0, ("dark\n" if len(call) == 3 else ""), ""
