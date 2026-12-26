"""Verify the bounded cold-launch example without starting an emulator."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from tools import external_reattach_example as example

_PACKAGE = "com.example.app"
_SERIAL = "emulator-5554"
_APP = {"package": _PACKAGE, "pid": 42, "uid": 10234, "start_ticks": 12345}
_ARGS = ["--session", "session", "--serial", _SERIAL, "--package", _PACKAGE]


def _result(stdout: str = "", code: int = 0, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, stdout, stderr)


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> Mock:
    run = Mock(spec=subprocess.run)
    monkeypatch.setattr(example.subprocess, "run", run)
    monkeypatch.setattr(example, "find_sdk_program", lambda *_args: "adb")
    return run


def _responses(last_app: dict[str, object]) -> list[subprocess.CompletedProcess[str]]:
    return [
        _result(), _result(code=1), _result(), _result("42\n"),
        _result(json.dumps({"ok": True, "app": _APP})),
        _result('{"ok":true,"entries":[]}'),
        _result(json.dumps({"ok": True, "app": last_app})),
    ]


@pytest.mark.parametrize("custom", [False, True])
def test_attach_sequence(
    runner: Mock, capsys: pytest.CaptureFixture[str], custom: bool,
) -> None:
    runner.side_effect = _responses(_APP)
    intent = ["--", "-n", f"{_PACKAGE}/.Main", "--es", "label", "two words"] if custom else []
    assert example.main([*_ARGS, *intent]) == 0
    assert json.loads(capsys.readouterr().out)["app"] == _APP
    force_stop, gone, launch, pid, *send = runner.call_args_list
    adb = ["adb", "-s", _SERIAL, "shell"]
    assert force_stop.args[0] == [*adb, "am force-stop com.example.app"]
    assert gone.args[0] == pid.args[0] == [*adb, "pidof", _PACKAGE]
    launch_command = (
        "am start -n com.example.app/.Main --es label 'two words'" if custom else
        "am start -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p com.example.app"
    )
    assert launch.args[0] == [*adb, launch_command]
    for request in send:
        assert request.args[0][:-1] == [
            sys.executable, "-m", "screenshot_tool.main", "--live-send", str(Path("session")),
        ]
    assert [json.loads(item.args[0][-1]) for item in send] == [
        {"command": "reattach_external", "package": _PACKAGE, "pid": 42},
        {"command": "read_text"},
        {"command": "reattach_external", "package": _PACKAGE, "pid": 42},
    ]
    assert all(0 < item.kwargs["timeout"] <= 90 for item in runner.call_args_list)


def test_pidof_error_does_not_confirm_stop(runner: Mock, capsys: pytest.CaptureFixture[str]) -> None:
    runner.side_effect = [_result(), _result(code=1, stderr="device offline")]
    assert example.main(_ARGS) == 1
    assert "pidof" in json.loads(capsys.readouterr().out)["error"]
    assert runner.call_count == 2


def test_multiple_processes_are_not_confused_with_no_process(
    runner: Mock, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner.side_effect = [_result(), _result("42 43\n")]
    clock = Mock(side_effect=[0, 0, 0, 15])
    monkeypatch.setattr(example, "monotonic", clock)
    monkeypatch.setattr(example, "sleep", Mock())
    assert example.main(_ARGS) == 1
    assert "did not stop" in json.loads(capsys.readouterr().out)["error"]
    assert runner.call_count == 2


def test_changed_identity_fails(runner: Mock, capsys: pytest.CaptureFixture[str]) -> None:
    runner.side_effect = _responses({**_APP, "start_ticks": 54321})
    assert example.main(_ARGS) == 1
    assert "identity changed" in json.loads(capsys.readouterr().out)["error"]


def test_invalid_package_never_reaches_adb(runner: Mock, capsys: pytest.CaptureFixture[str]) -> None:
    assert example.main([*_ARGS[:-1], "com.example;other"]) == 1
    assert "package" in json.loads(capsys.readouterr().out)["error"]
    assert runner.mock_calls == []
