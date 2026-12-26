"""Read-only adb evidence for an external Android process."""

import subprocess
from unittest.mock import Mock

import pytest

from screenshot_tool.android_app_process import AndroidAppProcess
from screenshot_tool.live_recovery_adb import AdbRunner
from screenshot_tool.live_types import LiveError

_PACKAGE = "com.example.app"
_SERIAL = "emulator-5554"
_STAT = "42 (app name (worker)) S " + "0 " * 18 + "123456 0\n"
_STATUS = "Name:\tapp name\nUid:\t10234\t10234\t10234\t10234\n"
_TCP_HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid\n"


def _result(stdout: str = "", code: int = 0, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, stdout, stderr)


@pytest.fixture
def runner() -> Mock:
    return Mock(spec=AdbRunner)


@pytest.fixture
def evidence(runner: Mock) -> AndroidAppProcess:
    return AndroidAppProcess(runner, "adb", _SERIAL)


def test_avd_name(evidence: AndroidAppProcess, runner: Mock) -> None:
    runner.run.return_value = _result("Fake_AVD\nOK\n")
    assert evidence.avd_name(0.75) == "Fake_AVD"
    assert runner.run.call_args.args[0] == ["adb", "-s", _SERIAL, "emu", "avd", "name"]
    assert runner.run.call_args.kwargs["timeout"] == 0.75


def test_identity(evidence: AndroidAppProcess, runner: Mock) -> None:
    runner.run.side_effect = [_result("42\n"), _result(_STAT + _STATUS)]
    identity = evidence.identity(_PACKAGE, 5.0)
    assert identity is not None
    assert (identity.package, identity.pid, identity.uid, identity.start_ticks) == (
        _PACKAGE, 42, 10234, 123456
    )
    pidof, proc = runner.run.call_args_list
    assert pidof.args[0] == ["adb", "-s", _SERIAL, "shell", "pidof", _PACKAGE]
    assert proc.args[0] == ["adb", "-s", _SERIAL, "shell", "cat", "/proc/42/stat", "/proc/42/status"]
    assert pidof.kwargs["timeout"] == 5.0
    assert 0 < proc.kwargs["timeout"] <= 5.0


@pytest.mark.parametrize("reply", [_result(code=1), _result("42 43\n")])
def test_no_unique_process(evidence: AndroidAppProcess, runner: Mock, reply: object) -> None:
    runner.run.return_value = reply
    assert evidence.identity(_PACKAGE, 1.0) is None
    runner.run.assert_called_once()


@pytest.mark.parametrize("reply", [_result(code=1, stderr="device offline"), _result("abc"), _result()])
def test_unreadable_pid(evidence: AndroidAppProcess, runner: Mock, reply: object) -> None:
    runner.run.return_value = reply
    with pytest.raises(LiveError, match="pidof"):
        evidence.identity(_PACKAGE, 1.0)


@pytest.mark.parametrize("output", [_STAT, _STATUS, _STAT + "Uid: x", "43" + _STAT[2:] + _STATUS])
def test_malformed_process_details(evidence: AndroidAppProcess, runner: Mock, output: str) -> None:
    runner.run.side_effect = [_result("42"), _result(output)]
    with pytest.raises(LiveError, match="process identity"):
        evidence.identity(_PACKAGE, 1.0)


@pytest.mark.parametrize(
    ("local", "remote", "state", "uid", "expected"),
    [
        ("0100007F:C123", "0100007F:223E", "01", 10234, True),
        ("0100007F:C123", "0100007F:223E", "01", 10235, False),
        ("0100007F:C123", "0100007F:223F", "01", 10234, False),
        ("0100007F:C123", "0100007F:223E", "06", 10234, False),
        ("0100007F:223E", "0100007F:C123", "01", 10234, False),
        ("0100007F:C123", "0202000A:223E", "01", 10234, False),
    ],
)
def test_established_connection_evidence(
    evidence: AndroidAppProcess, runner: Mock, local: str, remote: str,
    state: str, uid: int, expected: bool,
) -> None:
    row = f"0: {local} {remote} {state} 00000000:00000000 00:0 00000000 {uid} 0 42"
    runner.run.return_value = _result(_TCP_HEADER + row)
    assert evidence.has_connection(10234, 8766, 0.5) is expected
    assert runner.run.call_args.args[0] == ["adb", "-s", _SERIAL, "shell", "cat", "/proc/net/tcp"]
    assert runner.run.call_args.kwargs["timeout"] == 0.5


@pytest.mark.parametrize("output", ["", "Permission denied", _TCP_HEADER + "0: broken"])
def test_malformed_tcp_table(evidence: AndroidAppProcess, runner: Mock, output: str) -> None:
    runner.run.return_value = _result(output)
    with pytest.raises(LiveError, match="/proc/net/tcp"):
        evidence.has_connection(10234, 8766, 1.0)
