"""Read the process and TCP evidence for an Android app without changing it."""

import re
import subprocess
import time

from .android_emulator_runtime import run_adb
from .live_external_types import AppProcessIdentity, validate_android_package
from .live_recovery_adb import AdbRunner, read_avd_name
from .live_types import LiveError

_POSITIVE_DECIMAL = re.compile(r"[1-9][0-9]*")
_UID_LINE = re.compile(r"^Uid:[ \t]+([0-9]+)(?:[ \t]+[0-9]+){3}[ \t]*$", re.MULTILINE)
_STAT_START_TICKS = 19  # Field 22, counted after the PID and parenthesized name.
_TCP_TABLE = "/proc/net/tcp"
_TCP_ROW = re.compile(
    r"[0-9]+:\s+[\dA-F]{8}:[\dA-F]{4}\s+([\dA-F]{8}:[\dA-F]{4})\s+"
    r"([\dA-F]{2})(?:\s+\S+){3}\s+([0-9]+)(?:\s|$)"
)
_ESTABLISHED = "01"
_LOOPBACK = "0100007F"


class AndroidAppProcess:
    """Query process and socket evidence on a single emulator serial."""

    def __init__(self, runner: AdbRunner, adb: str, serial: str) -> None:
        self._runner = runner
        self._adb = adb
        self._serial = serial

    def avd_name(self, timeout: float) -> str:
        """Return the AVD that the selected adb serial currently identifies."""
        try:
            return read_avd_name(self._runner, self._adb, self._serial, timeout=timeout)
        except OSError as error:
            raise LiveError(f"could not read AVD name: {error}") from error

    def identity(self, package: str, timeout: float) -> AppProcessIdentity | None:
        """Return the identity of the package's sole main process, if present."""
        deadline = time.monotonic() + timeout
        pids = self.package_pids(package, timeout)
        if len(pids) != 1:
            return None
        pid = pids[0]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LiveError("timed out reading Android process identity")
        stat_path = f"/proc/{pid}/stat"
        result = self._shell(["cat", stat_path, f"/proc/{pid}/status"], remaining)
        if result.returncode != 0:
            raise LiveError(f"could not read Android process identity for PID {pid}")
        return _parse_identity(package, pid, result.stdout)

    def package_pids(self, package: str, timeout: float) -> tuple[int, ...]:
        """Return every PID reported for the validated package."""
        result = self._shell(["pidof", validate_android_package(package)], timeout)
        pids = result.stdout.split()
        if result.returncode == 1 and not pids and not result.stderr.strip():
            return ()
        if (
            result.returncode != 0
            or not pids
            or not all(_POSITIVE_DECIMAL.fullmatch(pid) for pid in pids)
        ):
            raise LiveError(f"adb pidof could not establish the process IDs for {package}")
        return tuple(int(pid) for pid in pids)

    def has_connection(self, uid: int, port: int, timeout: float) -> bool:
        """Check for an established socket from the app UID to the reverse port."""
        result = self._shell(["cat", _TCP_TABLE], timeout)
        if result.returncode != 0:
            raise LiveError(f"could not read {_TCP_TABLE}")
        return _has_socket(result.stdout, uid, f"{_LOOPBACK}:{port:04X}")

    def _shell(self, args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        try:
            return run_adb(
                self._runner,
                [self._adb, "-s", self._serial, "shell", *args],
                capture_output=True,
                check=False,
                text=True,
                timeout=timeout,
            )
        except OSError as error:
            raise LiveError(f"could not run adb shell {args[0]}: {error}") from error


def _parse_identity(package: str, pid: int, output: str) -> AppProcessIdentity:
    stat, _, status = output.partition("\n")
    _, parenthesis, fields = stat.rpartition(")")
    columns = fields.split()
    uid = _UID_LINE.search(status)
    if (
        not stat.startswith(f"{pid} (")
        or not parenthesis
        or len(columns) <= _STAT_START_TICKS
        or not columns[_STAT_START_TICKS].isascii()
        or not columns[_STAT_START_TICKS].isdecimal()
        or uid is None
    ):
        raise LiveError(f"malformed Android process identity for PID {pid}")
    return AppProcessIdentity(package, pid, int(uid[1]), int(columns[_STAT_START_TICKS]))


def _has_socket(output: str, uid: int, remote: str) -> bool:
    header, *rows = output.splitlines() if output else [""]
    if header.split()[:4] != ["sl", "local_address", "rem_address", "st"]:
        raise LiveError(f"malformed {_TCP_TABLE} header")
    found = False
    for row in rows:
        if not row.strip():
            continue
        match = _TCP_ROW.match(row.strip())
        if match is None:
            raise LiveError(f"malformed {_TCP_TABLE} row")
        address, state, owner = match.groups()
        if address == remote and state == _ESTABLISHED and int(owner) == uid:
            found = True
    return found
