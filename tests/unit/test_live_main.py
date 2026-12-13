"""Focused tests for the public live CLI modes."""

import json
from argparse import Namespace
from unittest.mock import MagicMock

import pytest

from screenshot_tool import live_main, main
from screenshot_tool.live_cli import LiveCLI
from screenshot_tool.live_config import LiveSettings, LiveTarget
from screenshot_tool.live_session import LiveSession


def run_main(monkeypatch, *arguments: str) -> int:
    monkeypatch.setattr(main, "setup_utf8_console", lambda: None)
    monkeypatch.setattr("sys.argv", ["screenshot-tool", *arguments])
    return main.main()


def test_live_start_requires_config(monkeypatch):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, "--live-start", "session")

    assert error.value.code == 2


def test_live_start_cannot_be_combined_with_live(monkeypatch):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, "--config", "config.json", "--live", "--live-start", "session")

    assert error.value.code == 2


def test_live_send_requires_folder_and_json(monkeypatch):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, "--live-send", "session")

    assert error.value.code == 2


@pytest.mark.parametrize("mode", ["send", "stop"])
def test_one_shot_modes_bypass_config_and_idle_checks(monkeypatch, tmp_path, mode, capsys):
    def fail(*_args, **_kwargs):
        raise AssertionError("one-shot commands must not load config or check idle state")

    monkeypatch.setattr("screenshot_tool.main.config.load_config", fail)
    monkeypatch.setattr("screenshot_tool.main.idle_guard.warn_if_active", fail)
    if mode == "send":
        result = run_main(monkeypatch, "--live-send", str(tmp_path), '{"command":"start"}')
        assert result == 3
        assert json.loads(capsys.readouterr().out)["ok"] is False
    else:
        result = run_main(monkeypatch, "--live-stop", str(tmp_path))
        assert result == 0
        assert json.loads(capsys.readouterr().out) == {"ok": True, "stopped": False}


@pytest.mark.parametrize("arguments", [["--live-stop-owned", "session"], ["--live-status"], ["--live-status", "session"]])
def test_owned_one_shot_modes_bypass_config_and_idle_checks(monkeypatch, arguments):
    calls = []

    def dispatch(args):
        calls.append(args)
        return 0

    monkeypatch.setattr(live_main, "dispatch_one_shot", dispatch)
    monkeypatch.setattr("screenshot_tool.main.config.load_config", lambda *_: pytest.fail("loaded config"))
    monkeypatch.setattr("screenshot_tool.main.idle_guard.warn_if_active", lambda: pytest.fail("checked idle"))

    assert run_main(monkeypatch, *arguments) == 0
    assert len(calls) == 1


@pytest.mark.parametrize("arguments", [["--live-status", "folder", "--live-send", "folder", "{}"], ["--live-status", "--live"]])
def test_live_status_rejects_conflicting_modes(monkeypatch, arguments):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, *arguments)
    assert error.value.code == 2


def test_live_main_dispatches_stop_owned_and_status(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(live_main, "owned_status", lambda folder: calls.append(("status", folder)) or {"ok": True})
    monkeypatch.setattr(live_main, "cleanup_owned", lambda folder, owner: calls.append(("cleanup", folder, owner)) or type("R", (), {"to_data": lambda _self: {"ok": True}, "exit_code": 0})())
    monkeypatch.setattr(live_main, "_owner_from_environment", lambda: "caller")

    assert run_main(monkeypatch, "--live-stop-owned", str(tmp_path)) == 0
    assert run_main(monkeypatch, "--live-status", str(tmp_path)) == 0
    assert calls == [("cleanup", str(tmp_path), "caller"), ("status", str(tmp_path))]


def test_live_start_rejects_target_options_without_live_mode(monkeypatch):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, "--target", "windows")

    assert error.value.code == 2


def test_live_log_dir_requires_live_mode(monkeypatch, capsys):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, "--live-log-dir", "logs")

    assert error.value.code == 2
    assert "--live-log-dir requires --live" in capsys.readouterr().err


def test_live_log_dir_rejected_with_live_start(monkeypatch, capsys):
    with pytest.raises(SystemExit) as error:
        run_main(
            monkeypatch,
            "--config",
            "config.json",
            "--live-start",
            "session",
            "--live-log-dir",
            "logs",
        )

    assert error.value.code == 2
    assert "--live-log-dir requires --live" in capsys.readouterr().err


@pytest.mark.parametrize("log_dir", ["logs", None])
def test_run_live_passes_log_dir_to_live_session(monkeypatch, tmp_path, log_dir):
    settings = LiveSettings(
        target=LiveTarget.ANDROID_EMULATOR,
        port=8766,
        project_dir=tmp_path,
    )
    live_session = MagicMock(spec=LiveSession)
    live_cli = MagicMock(spec=LiveCLI)
    live_cli.run.return_value = 0
    monkeypatch.setattr(live_main, "LiveSession", live_session)
    monkeypatch.setattr(live_main, "LiveCLI", lambda *_args: live_cli)
    args = Namespace(
        live_start=None,
        live_log_dir=str(tmp_path / log_dir) if log_dir else None,
    )

    assert live_main.run_live(args, settings) == 0

    expected_log_dir = tmp_path / log_dir if log_dir else None
    live_session.assert_called_once_with(settings, log_dir=expected_log_dir)
