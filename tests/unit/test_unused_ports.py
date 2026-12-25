"""Isolated checks for selecting a test endpoint outside automatic TCP allocation."""

import socket
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, Mock, call

import pytest
import unused_ports

from screenshot_tool import live_recovery_device_identity


def test_windows_reads_both_tcp_families_independent_of_labels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(unused_ports, "system", lambda: "Windows")
    run = Mock(
        spec=subprocess.run,
        side_effect=[
            subprocess.CompletedProcess([], 0, stdout=b"TCP\r\nInicio: 49152\r\nTotal: 16384\r\n"),
            subprocess.CompletedProcess([], 0, stdout=b"TCP\r\nD\xe9but: 20000\r\nTotal: 1000\r\n"),
        ],
    )
    monkeypatch.setattr(unused_ports.subprocess, "run", run)

    assert unused_ports._automatic_tcp_ranges() == (range(49152, 65536), range(20000, 21000))
    assert [entry.args[0] for entry in run.call_args_list] == [
        ["netsh", "int", "ipv4", "show", "dynamicport", "tcp"],
        ["netsh", "int", "ipv6", "show", "dynamicport", "tcp"],
    ]
    for entry in run.call_args_list:
        assert entry.kwargs["check"] is True
        assert 0 < entry.kwargs["timeout"] <= 5


def test_linux_reads_the_current_tcp_range(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unused_ports, "system", lambda: "Linux")
    range_file = Mock(spec=Path)
    range_file.read_text.return_value = "32768\t60999\n"
    monkeypatch.setattr(unused_ports, "_LINUX_PORT_RANGE_FILE", range_file)

    assert unused_ports._automatic_tcp_ranges() == (range(32768, 61000),)
    range_file.read_text.assert_called_once()


def test_unreadable_linux_range_stops_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unused_ports, "system", lambda: "Linux")
    range_file = Mock(spec=Path)
    range_file.read_text.side_effect = PermissionError("range file unreadable")
    monkeypatch.setattr(unused_ports, "_LINUX_PORT_RANGE_FILE", range_file)

    with pytest.raises(RuntimeError, match="range file unreadable"):
        unused_ports.checked_unused_port_pair()


def test_macos_normalizes_descending_ranges(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unused_ports, "system", lambda: "Darwin")
    run = Mock(
        spec=subprocess.run,
        return_value=subprocess.CompletedProcess(
            [],
            0,
            stdout=b"50000\n40000\n62000\n60000\n",
        ),
    )
    monkeypatch.setattr(unused_ports.subprocess, "run", run)

    assert unused_ports._automatic_tcp_ranges() == (range(40000, 50001), range(60000, 62001))
    assert run.call_args.args[0] == [
        "sysctl",
        "-n",
        "net.inet.ip.portrange.first",
        "net.inet.ip.portrange.last",
        "net.inet.ip.portrange.hifirst",
        "net.inet.ip.portrange.hilast",
    ]
    assert 0 < run.call_args.kwargs["timeout"] <= 5


@pytest.mark.parametrize(
    "output",
    ["garbage", "2000", "2000 3000 4000", "0 2000", "5000 4000", "5000 65536"],
)
def test_malformed_linux_range_stops_selection(
    monkeypatch: pytest.MonkeyPatch,
    output: str,
) -> None:
    monkeypatch.setattr(unused_ports, "system", lambda: "Linux")
    range_file = Mock(spec=Path)
    range_file.read_text.return_value = output
    monkeypatch.setattr(unused_ports, "_LINUX_PORT_RANGE_FILE", range_file)

    with pytest.raises(RuntimeError, match="automatic TCP port ranges on Linux"):
        unused_ports.checked_unused_port_pair()


@pytest.mark.parametrize(
    "output",
    [b"Only a start: 2000\r\n", b"Start: 2000\r\nCount: 0\r\n", b"Start: 65000\r\nCount: 1000\r\n"],
)
def test_rejects_bad_windows_start_or_count(
    monkeypatch: pytest.MonkeyPatch,
    output: bytes,
) -> None:
    monkeypatch.setattr(unused_ports, "system", lambda: "Windows")
    run = Mock(spec=subprocess.run, return_value=subprocess.CompletedProcess([], 0, stdout=output))
    monkeypatch.setattr(unused_ports.subprocess, "run", run)

    with pytest.raises(RuntimeError, match="automatic TCP port ranges on Windows"):
        unused_ports.checked_unused_port_pair()


def test_discovery_timeout_stops_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unused_ports, "system", lambda: "Windows")
    run = Mock(spec=subprocess.run, side_effect=subprocess.TimeoutExpired("netsh", 5))
    monkeypatch.setattr(unused_ports.subprocess, "run", run)

    with pytest.raises(RuntimeError, match="automatic TCP port ranges on Windows"):
        unused_ports.checked_unused_port_pair()


def test_unsupported_host_has_no_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unused_ports, "system", lambda: "Other")

    with pytest.raises(RuntimeError, match="unsupported OS: Other"):
        unused_ports.checked_unused_port_pair()


@pytest.fixture(autouse=True)
def socket_factory(monkeypatch: pytest.MonkeyPatch) -> Mock:
    factory = Mock(spec=socket.socket)
    socket_module = Mock(
        spec=socket,
        socket=factory,
        AF_INET=socket.AF_INET,
        SOCK_STREAM=socket.SOCK_STREAM,
    )
    monkeypatch.setattr(live_recovery_device_identity, "socket", socket_module)
    return factory


def _socket(bind_error: OSError | None = None) -> MagicMock:
    probe = MagicMock(spec=socket.socket)
    probe.__enter__.return_value = probe
    probe.close.return_value = None
    probe.__exit__.side_effect = lambda *_args: probe.close()
    probe.bind.side_effect = bind_error
    return probe


@pytest.mark.parametrize(
    ("excluded", "reverse", "expected"),
    [
        ((range(1025, 6000), range(6001, 6005)), False, 6005),
        ((range(1024, 5553), range(5686, 65536)), False, 5684),
        ((range(1, 65534),), True, 65534),
    ],
)
def test_pair_excludes_ranges_and_respects_port_bounds(
    monkeypatch: pytest.MonkeyPatch,
    socket_factory: Mock,
    excluded: tuple[range, ...],
    reverse: bool,
    expected: int,
) -> None:
    monkeypatch.setattr(unused_ports, "_automatic_tcp_ranges", lambda: excluded)
    monkeypatch.setattr(
        unused_ports, "shuffle", lambda candidates: candidates.sort(reverse=reverse)
    )
    first, second = _socket(), _socket()
    socket_factory.side_effect = [first, second]

    assert unused_ports.checked_unused_port_pair() == expected

    first.bind.assert_called_once_with(("127.0.0.1", expected))
    second.bind.assert_called_once_with(("127.0.0.1", expected + 1))
    for probe in (first, second):
        probe.close.assert_called_once_with()
        probe.setsockopt.assert_not_called()
    assert socket_factory.call_args_list == [call(socket.AF_INET, socket.SOCK_STREAM)] * 2


def test_bind_failure_closes_probes_and_tries_another_pair(
    monkeypatch: pytest.MonkeyPatch,
    socket_factory: Mock,
) -> None:
    excluded = (range(1026, 1027), range(1029, 65536))
    monkeypatch.setattr(unused_ports, "_automatic_tcp_ranges", lambda: excluded)
    monkeypatch.setattr(unused_ports, "shuffle", list.sort)
    probes = [_socket(), _socket(OSError("port busy")), _socket(), _socket()]
    socket_factory.side_effect = probes

    assert unused_ports.checked_unused_port_pair() == 1027

    for probe, port in zip(probes, (1024, 1025, 1027, 1028), strict=True):
        probe.bind.assert_called_once_with(("127.0.0.1", port))
        probe.close.assert_called_once_with()


def test_all_eligible_ports_busy_stops_at_attempt_limit(
    monkeypatch: pytest.MonkeyPatch,
    socket_factory: Mock,
) -> None:
    monkeypatch.setattr(unused_ports, "_automatic_tcp_ranges", lambda: (range(49152, 65536),))
    monkeypatch.setattr(unused_ports, "shuffle", list.sort)
    probe = _socket(OSError("port busy"))
    socket_factory.return_value = probe

    with pytest.raises(RuntimeError, match="No unused adjacent TCP ports"):
        unused_ports.checked_unused_port_pair()

    assert probe.bind.call_count == unused_ports._MAX_PAIR_ATTEMPTS
    assert probe.bind.call_args_list == [
        call(("127.0.0.1", port)) for port in range(1024, 1024 + unused_ports._MAX_PAIR_ATTEMPTS)
    ]
    assert probe.close.call_count == probe.bind.call_count


def test_no_eligible_pair_fails_without_binding(
    monkeypatch: pytest.MonkeyPatch,
    socket_factory: Mock,
) -> None:
    monkeypatch.setattr(unused_ports, "_automatic_tcp_ranges", lambda: (range(1, 65536),))

    with pytest.raises(RuntimeError, match="No unused adjacent TCP ports"):
        unused_ports.checked_unused_port_pair()

    socket_factory.assert_not_called()
