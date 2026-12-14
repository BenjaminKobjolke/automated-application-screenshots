"""Focused tests for the public live CLI modes."""

import io
import json
from argparse import Namespace
from unittest.mock import MagicMock

import pytest

from screenshot_tool import live_main, live_recovery_cli, main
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
    monkeypatch.setattr(
        live_main,
        "dispatch_owned_stop",
        lambda folder, owner, *_args, **_kwargs: calls.append(
            ("cleanup", folder, owner)
        )
        or type("R", (), {"to_data": lambda _self: {"ok": True}, "exit_code": 0})(),
    )
    monkeypatch.setattr(live_main, "_owner_from_environment", lambda: "caller")

    assert run_main(monkeypatch, "--live-stop-owned", str(tmp_path)) == 0
    assert run_main(monkeypatch, "--live-status", str(tmp_path)) == 0
    assert calls == [("cleanup", str(tmp_path), "caller"), ("status", str(tmp_path))]


def test_recovery_one_shot_bypasses_config_and_idle_checks(monkeypatch, tmp_path):
    calls = []

    def dispatch(folder, generation, request_file):
        calls.append((folder, generation, request_file))
        return 0

    monkeypatch.setattr(live_main, "recover_owned_cli", dispatch, raising=False)
    monkeypatch.setattr("screenshot_tool.main.config.load_config", lambda *_: pytest.fail("loaded config"))
    monkeypatch.setattr("screenshot_tool.main.idle_guard.warn_if_active", lambda: pytest.fail("checked idle"))

    assert run_main(
        monkeypatch,
        "--live-recover-owned", str(tmp_path),
        "--expected-generation", "generation-a",
        "--restore-request", str(tmp_path / "restore.json"),
    ) == 0
    assert calls == [(str(tmp_path), "generation-a", str(tmp_path / "restore.json"))]


def test_expected_generation_is_optional_for_owned_stop(monkeypatch, tmp_path):
    calls = []
    monkeypatch.delenv("TICKETS_SHARED_DRIVER_GENERATION", raising=False)
    monkeypatch.setattr(
        live_main,
        "dispatch_owned_stop",
        lambda folder, owner, generation, request, **_kwargs: calls.append(
            (folder, owner, generation, request)
        )
        or type("R", (), {"to_data": lambda _self: {"ok": True}, "exit_code": 0})(),
    )
    monkeypatch.setattr(live_main, "_owner_from_environment", lambda: "caller")

    assert run_main(
        monkeypatch,
        "--live-stop-owned", str(tmp_path),
        "--expected-generation", "generation-a",
    ) == 0
    assert calls == [(str(tmp_path), "caller", "generation-a", None)]


def test_owned_stop_reads_generation_from_environment_and_forwards_request(
    monkeypatch, tmp_path
):
    calls = []
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_GENERATION", "generation-a")
    monkeypatch.setattr(live_main, "_owner_from_environment", lambda: "caller")
    monkeypatch.setattr(
        live_main,
        "dispatch_owned_stop",
        lambda folder, owner, generation, request_file, **kwargs: calls.append(
            (folder, owner, generation, request_file, kwargs["environment_generation"])
        )
        or type("R", (), {"to_data": lambda _self: {"ok": True}, "exit_code": 0})(),
        raising=False,
    )

    assert run_main(
        monkeypatch,
        "--live-stop-owned", str(tmp_path),
        "--restore-request", str(tmp_path / "restore.json"),
    ) == 0

    assert calls == [
        (str(tmp_path), "caller", None, str(tmp_path / "restore.json"), "generation-a")
    ]


def test_owned_stop_rejects_conflicting_generation_inputs_before_dispatch(monkeypatch, tmp_path):
    monkeypatch.setenv("TICKETS_SHARED_DRIVER_GENERATION", "generation-env")

    result = run_main(
        monkeypatch,
        "--live-stop-owned", str(tmp_path),
        "--expected-generation", "generation-arg",
    )

    assert result == 2


@pytest.mark.parametrize(
    "arguments",
    [
        ["--live-recover-owned", "folder", "--restore-request", "request.json"],
        ["--live-recover-owned", "folder", "--expected-generation", "g"],
        ["--expected-generation", "g"],
        ["--restore-request", "request.json"],
        ["--live-recover-owned", "folder", "--expected-generation", "g", "--restore-request", "request.json", "--live-status"],
    ],
)
def test_recovery_options_require_a_complete_unambiguous_one_shot(monkeypatch, arguments):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, *arguments)

    assert error.value.code == 2


def test_restore_request_is_allowed_for_owned_stop_but_not_ordinary_stop(monkeypatch, tmp_path):
    with pytest.raises(SystemExit) as error:
        run_main(monkeypatch, "--live-stop", str(tmp_path), "--restore-request", "request.json")
    assert error.value.code == 2


def test_recovery_cli_sanitizes_invalid_request_file(tmp_path):
    request_file = tmp_path / "restore.json"
    request_file.write_text('{"token":"do-not-echo"}', encoding="utf-8")
    output = io.StringIO()

    result = live_recovery_cli.recover_owned_cli(
        str(tmp_path), "generation-a", str(request_file), output=output
    )

    reply = json.loads(output.getvalue())
    assert result == 2
    assert reply["operation"] == "recover_owned"
    assert reply["reason"] == "invalid_request"
    assert reply["restoration_complete"] is False
    assert "do-not-echo" not in output.getvalue()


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
