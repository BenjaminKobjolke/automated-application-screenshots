"""Tiny adb and emulator stand-in for Android live-session integration tests."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def _state() -> Path:
    return Path(os.environ["FAKE_ANDROID_STATE"])


def _running() -> Path:
    path = _state() / "running"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _disk(avd: str) -> Path:
    path = _state() / "disk" / avd
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read_json(path: Path, default: object) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _active_avd(serial: str) -> str | None:
    try:
        value = (_running() / serial).read_text(encoding="utf-8")
        data = json.loads(value)
    except (OSError, ValueError):
        return value.strip() if "value" in locals() else None
    return data.get("avd") if isinstance(data, dict) else None


def _active_state(serial: str, avd: str) -> Path:
    runtime = _state() / "runtime" / serial
    return runtime if runtime.is_dir() else _disk(avd)


def _persist_shutdown_state(serial: str) -> None:
    avd = _active_avd(serial)
    runtime = _state() / "runtime" / serial
    if avd is None or not runtime.is_dir():
        return
    # Recovery may terminate the emulator process as soon as its serial disappears.
    _barrier("shutdown disk write")
    disk = _disk(avd)
    for item in runtime.iterdir():
        if item.is_file():
            (disk / item.name).write_bytes(item.read_bytes())


def _device_state(serial: str) -> str:
    shutdown = _read_json(_state() / "offline" / f"{serial}.json", None)
    shutdown_until = shutdown.get("deadline") if isinstance(shutdown, dict) else None
    if isinstance(shutdown_until, (int, float)):
        if time.monotonic() < shutdown_until:
            return str(shutdown.get("state", "offline"))
        (_state() / "offline" / f"{serial}.json").unlink(missing_ok=True)
        (_running() / serial).unlink(missing_ok=True)
        (_state() / "devices" / f"{serial}.state").unlink(missing_ok=True)
        return "absent"
    marker = _state() / "devices" / f"{serial}.state"
    try:
        value = marker.read_text(encoding="utf-8").strip()
    except OSError:
        value = "device"
    return value if value in {"device", "offline", "unauthorized"} else "offline"


def _offline_until(serial: str) -> float | None:
    value = _read_json(_state() / "offline" / f"{serial}.json", None)
    if isinstance(value, dict) and isinstance(value.get("deadline"), (int, float)):
        return float(value["deadline"])
    return None


def _avd_name_unreadable(serial: str) -> bool:
    value = _read_json(_state() / "offline" / f"{serial}.json", None)
    return (
        isinstance(value, dict)
        and value.get("state") == "device"
        and isinstance(value.get("deadline"), (int, float))
        and time.monotonic() < float(value["deadline"])
    )


def _begin_offline_shutdown(serial: str, duration: float, state: str = "offline") -> None:
    marker = _state() / "offline" / f"{serial}.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps({"deadline": time.monotonic() + duration, "state": state}), encoding="utf-8"
    )
    device_marker = _state() / "devices" / f"{serial}.state"
    device_marker.parent.mkdir(parents=True, exist_ok=True)
    device_marker.write_text(state, encoding="utf-8")


def _should_fail(command: str) -> bool:
    configured = os.environ.get("FAKE_ANDROID_FAIL_COMMAND", "")
    if not configured or configured not in command:
        return False
    once = _state() / "fail-once" / configured
    if once.exists():
        once.unlink()
        return True
    return os.environ.get("FAKE_ANDROID_FAIL_ALWAYS") == "1"


def _barrier(command: str) -> None:
    configured = os.environ.get("FAKE_ANDROID_BARRIER_COMMAND", "")
    if not configured or configured not in command:
        return
    barrier = _state() / "barrier"
    barrier.mkdir(parents=True, exist_ok=True)
    (barrier / f"{os.getpid()}.reached").touch()
    deadline = time.monotonic() + 60
    while not (barrier / "release").exists() and time.monotonic() < deadline:
        time.sleep(0.02)


def _log(message: str) -> None:
    lock_path = _state() / "calls.lock"
    with lock_path.open("r+b") as lock:
        if os.name == "nt":
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            with (_state() / "calls.log").open("a", encoding="utf-8") as stream:
                stream.write(message + "\n")
                stream.flush()
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _emulator(args: list[str]) -> int:
    try:
        avd = args[args.index("-avd") + 1]
    except (ValueError, IndexError):
        return 2
    try:
        serial_number = int(args[args.index("-port") + 1])
    except (ValueError, IndexError):
        serial_number = next(
            number
            for number in range(5554, 10000, 2)
            if not (_running() / f"emulator-{number}").exists()
        )
    serial = f"emulator-{serial_number}"
    running = _running() / serial
    _log(f"start {avd} {serial} {' '.join(args)}")
    _log(f"launch-path {os.environ.get('PATH', '')}")
    source = _state() / "snapshots" / avd if "-no-snapshot-load" not in args else _disk(avd)
    runtime = _state() / "runtime" / serial
    runtime.mkdir(parents=True, exist_ok=True)
    if source.exists():
        for item in source.iterdir():
            if item.is_file():
                (runtime / item.name).write_bytes(item.read_bytes())
    running.write_text(json.dumps({"avd": avd, "pid": os.getpid()}), encoding="utf-8")
    while running.exists():
        deadline = _offline_until(serial)
        if deadline is not None and time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        return 2
    mode, args = sys.argv[1], sys.argv[2:]
    if mode == "adb":
        from fake_android_sdk_adb import adb

        return adb(args)
    if mode == "emulator":
        return _emulator(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
