"""Select loopback test endpoints outside the host's automatic TCP port ranges."""

import re
import subprocess
from pathlib import Path
from platform import system
from random import shuffle

from screenshot_tool.live_recovery_device_identity import port_is_available

_LINUX_PORT_RANGE_FILE = Path("/proc/sys/net/ipv4/ip_local_port_range")
_MACOS_PORT_RANGE_KEYS = (
    "net.inet.ip.portrange.first",
    "net.inet.ip.portrange.last",
    "net.inet.ip.portrange.hifirst",
    "net.inet.ip.portrange.hilast",
)
_FIRST_UNPRIVILEGED_PORT = 1024
_LAST_TCP_PORT = 65535
_EMULATOR_PORTS = range(5554, 5684)
_DISCOVERY_TIMEOUT = 5
_MAX_PAIR_ATTEMPTS = 64


def _checked_range(first: int, last: int) -> range:
    if not 1 <= first <= last <= _LAST_TCP_PORT:
        raise ValueError(f"invalid TCP port range {first} through {last}")
    return range(first, last + 1)


def _read_command(*command: str) -> bytes:
    return subprocess.run(
        list(command),
        capture_output=True,
        check=True,
        timeout=_DISCOVERY_TIMEOUT,
    ).stdout


def _windows_tcp_range(family: str) -> range:
    output = _read_command("netsh", "int", family, "show", "dynamicport", "tcp")
    # Match the numeric fields without decoding localized labels in the console code page.
    fields = re.findall(rb":[ \t]*([0-9]+)[ \t]*\r?$", output, re.MULTILINE)
    if len(fields) != 2:
        raise ValueError(f"expected a start port and port count for {family}")
    first, count = map(int, fields)
    return _checked_range(first, first + count - 1)


def _automatic_tcp_ranges() -> tuple[range, ...]:
    host_os = system()
    try:
        if host_os == "Windows":
            return _windows_tcp_range("ipv4"), _windows_tcp_range("ipv6")
        if host_os == "Linux":
            first, last = map(int, _LINUX_PORT_RANGE_FILE.read_text(encoding="ascii").split())
            return (_checked_range(first, last),)
        if host_os == "Darwin":
            first, last, hifirst, hilast = map(
                int, _read_command("sysctl", "-n", *_MACOS_PORT_RANGE_KEYS).split()
            )
            return (
                _checked_range(*sorted((first, last))),
                _checked_range(*sorted((hifirst, hilast))),
            )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise RuntimeError(
            f"Cannot read automatic TCP port ranges on {host_os}: {error}"
        ) from error
    raise RuntimeError(f"Cannot read automatic TCP port ranges on unsupported OS: {host_os}")


def checked_unused_port_pair() -> int:
    """Return the first of two bindable ports, releasing both checks before returning."""
    automatic_ranges = _automatic_tcp_ranges()
    excluded = (*automatic_ranges, _EMULATOR_PORTS)
    candidates = [
        port
        for port in range(_FIRST_UNPRIVILEGED_PORT, _LAST_TCP_PORT)
        if all(port not in ports and port + 1 not in ports for ports in excluded)
    ]
    shuffle(candidates)
    attempts = candidates[:_MAX_PAIR_ATTEMPTS]
    for port in attempts:
        if port_is_available(port):
            return port
    raise RuntimeError(
        f"No unused adjacent TCP ports found after {len(attempts)} pair probes "
        f"outside automatic TCP ranges {automatic_ranges} and emulator ports"
    )
