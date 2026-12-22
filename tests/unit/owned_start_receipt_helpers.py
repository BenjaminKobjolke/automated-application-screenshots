"""Shared isolated store, fake server launch and start helpers for owned-start receipt tests."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from live_owned_fakes import publish_as_registered_server

from screenshot_tool import live_owned_start
from screenshot_tool.live_acquisition_store import AcquisitionStore
from screenshot_tool.live_acquisition_types import OwnedStartRequest
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_control import SessionFile
from screenshot_tool.live_reservations import ReservationStore
from screenshot_tool.process_tree import ProcessIdentity

AVD = "Pixel_9_Demos"
OWNER = "caller-a"
REQUEST = OwnedStartRequest("attempt-1", "app-generation-1", 1, AVD)


def settings_for(tmp_path: Path, avd: str | None = AVD) -> LiveSettings:
    return LiveSettings(target=LiveTarget.ANDROID_EMULATOR, port=8766, avd=avd, project_dir=tmp_path, start_timeout=1)


def make_env(monkeypatch, tmp_path):
    """Isolated store and folder with a fake server launch that never touches a real SDK."""
    spawn = MagicMock(spec=live_owned_start.spawn_server, return_value=SimpleNamespace(pid=123, stdin=io.BytesIO()))
    monkeypatch.setattr(live_owned_start, "spawn_server", spawn)
    monkeypatch.setattr(live_owned_start.ProcessIdentity, "capture", lambda pid, marker: ProcessIdentity(pid, 1.0, marker))
    store = ReservationStore(tmp_path / "reservations")
    session = SessionFile(1234, "secret", 123, 64, 128)
    monkeypatch.setattr(live_owned_start, "await_session_file", publish_as_registered_server(store, session))
    monkeypatch.setattr(live_owned_start, "send_line", lambda *_a, **_k: {"ok": True, "device": "emulator-5554"})
    return SimpleNamespace(folder=tmp_path / "session", store=store, spawn=spawn, tmp=tmp_path)


def start(env, *, owner=OWNER, request=REQUEST, avd=AVD, output=None):
    output = output if output is not None else io.StringIO()
    code = live_owned_start.start_owned(env.folder, settings_for(env.tmp, avd), owner, output, store=env.store, request=request)
    return code, json.loads(output.getvalue())


def stored(env, owner=OWNER, request=REQUEST):
    return AcquisitionStore.for_reservations(env.store).replay(owner, request, env.folder).record
