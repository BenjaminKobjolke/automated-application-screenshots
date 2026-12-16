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


def _device_state(serial: str) -> str:
    marker = _state() / "devices" / f"{serial}.state"
    try:
        value = marker.read_text(encoding="utf-8").strip()
    except OSError:
        value = "device"
    return value if value in {"device", "offline", "unauthorized"} else "offline"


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


def _adb(args: list[str]) -> int:
    _log("adb " + " ".join(args))
    if args == ["devices"]:
        _barrier("adb devices")
        if _should_fail("adb devices"):
            print("unreadable inventory", file=sys.stderr)
            return 1
        print("List of devices attached")
        for item in sorted(_running().iterdir()):
            print(f"{item.name}\t{_device_state(item.name)}")
        return 0

    if len(args) < 3 or args[0] != "-s":
        return 0
    serial = args[1]
    command = args[2:]
    state = _state()
    command_text = "adb -s " + serial + " " + " ".join(command)
    _barrier(command_text)
    if _should_fail(command_text):
        print("fake command failure", file=sys.stderr)
        return 1
    if command == ["emu", "avd", "name"]:
        path = _running() / serial
        if path.exists():
            print(_active_avd(serial) or "")
            print("OK")
    elif command == ["wait-for-device"]:
        return 0
    elif command == ["shell", "getprop", "sys.boot_completed"]:
        print("1")
    elif command[:3] == ["shell", "monkey", "-p"] and len(command) == 5:
        (state / "foreground").write_text(command[3], encoding="utf-8")
    elif command == ["shell", "dumpsys", "power"]:
        awake = not (state / "asleep").exists()
        print(f"mWakefulness={'Awake' if awake else 'Asleep'}")
    elif command == ["shell", "dumpsys", "window", "policy"]:
        locked = (state / "keyguard").exists()
        print(f"mShowingLockscreen={str(locked).lower()}")
        print(f"mKeyguardShowing={str(locked).lower()}")
    elif command == ["shell", "input", "keyevent", "KEYCODE_SLEEP"]:
        (state / "asleep").touch()
    elif command == ["shell", "input", "keyevent", "KEYCODE_WAKEUP"]:
        (state / "asleep").unlink(missing_ok=True)
    elif command == ["shell", "wm", "dismiss-keyguard"]:
        if os.environ.get("FAKE_ANDROID_PERSISTENT_LOCK") != "1":
            (state / "keyguard").unlink(missing_ok=True)
    elif command == ["shell", "dumpsys", "activity", "activities"]:
        foreground_file = _state() / "foreground"
        package = (
            foreground_file.read_text(encoding="utf-8").strip()
            if foreground_file.exists()
            else "com.example.app"
        )
        print(f"topResumedActivity=ActivityRecord{{1 u0 {package}/.Main t1}}")
    elif command == ["shell", "wm", "size"]:
        print("Physical size: 1080x2400")
    elif command == ["shell", "dumpsys", "display"]:
        print("mOverrideDisplayInfo=DisplayInfo{rotation 0}")
    elif len(command) == 8 and command[:6] == [
        "shell", "cmd", "package", "list", "packages", "--user"
    ]:
        package = command[7]
        avd = _active_avd(serial)
        packages = _read_json(_active_state(serial, avd) / "packages.json", []) if avd else []
        if isinstance(packages, list) and package in packages:
            print(f"package:{package}")
    elif command[:3] == ["shell", "pm", "uninstall"] and len(command) == 4:
        avd = _active_avd(serial)
        if avd:
            package_file = _active_state(serial, avd) / "packages.json"
            packages = _read_json(package_file, [])
            if isinstance(packages, list):
                package_file.write_text(
                    json.dumps([item for item in packages if item != command[3]]),
                    encoding="utf-8",
                )
        print("Success")
    elif len(command) == 5 and command[:3] == ["shell", "settings", "get"]:
        avd = _active_avd(serial)
        settings = _read_json(_active_state(serial, avd) / "settings.json", {}) if avd else {}
        namespace, key = command[3:]
        value = settings.get(namespace, {}).get(key) if isinstance(settings, dict) else None
        print(value if value is not None else "null")
    elif len(command) == 6 and command[:3] == ["shell", "settings", "put"]:
        avd = _active_avd(serial)
        if avd:
            settings_file = _active_state(serial, avd) / "settings.json"
            settings = _read_json(settings_file, {})
            if isinstance(settings, dict):
                settings.setdefault(command[3], {})[command[4]] = command[5]
                settings_file.write_text(json.dumps(settings), encoding="utf-8")
    elif len(command) == 5 and command[:3] == ["shell", "settings", "delete"]:
        avd = _active_avd(serial)
        if avd:
            settings_file = _active_state(serial, avd) / "settings.json"
            settings = _read_json(settings_file, {})
            if isinstance(settings, dict):
                settings.get(command[3], {}).pop(command[4], None)
                settings_file.write_text(json.dumps(settings), encoding="utf-8")
    elif command[:3] == ["shell", "cmd", "connectivity"] and len(command) == 5:
        avd = _active_avd(serial)
        if avd:
            settings_file = _active_state(serial, avd) / "settings.json"
            settings = _read_json(settings_file, {})
            if isinstance(settings, dict):
                global_settings = settings.setdefault("global", {})
                global_settings["airplane_mode_on"] = "0" if command[4] == "disable" else "1"
                settings_file.write_text(json.dumps(settings), encoding="utf-8")
    elif command == ["shell", "sync"]:
        if os.environ.get("FAKE_ANDROID_SYNC_DELAY"):
            time.sleep(float(os.environ["FAKE_ANDROID_SYNC_DELAY"]))
    elif command == ["exec-out", "screencap", "-p"]:
        sys.stdout.buffer.write(b"\x89PNG\r\n\x1a\n" + b"device-screencap")
    elif command == ["exec-out", "cat", "/sdcard/window_dump.xml"]:
        print(
            '<hierarchy><node text="USE THIS FOLDER" content-desc="" '
            'bounds="[100,200][500,300]" /></hierarchy>'
        )
    elif command == ["emu", "kill"]:
        _log("kill " + serial)
        (_running() / serial).unlink(missing_ok=True)
    return 0


def _emulator(args: list[str]) -> int:
    try:
        avd = args[args.index("-avd") + 1]
    except (ValueError, IndexError):
        return 2
    try:
        serial_number = int(args[args.index("-port") + 1])
    except (ValueError, IndexError):
        serial_number = next(
            number for number in range(5554, 10000, 2)
            if not (_running() / f"emulator-{number}").exists()
        )
    serial = f"emulator-{serial_number}"
    running = _running() / serial
    _log(f"start {avd} {serial} {' '.join(args)}")
    source = _state() / "snapshots" / avd if "-no-snapshot-load" not in args else _disk(avd)
    runtime = _state() / "runtime" / serial
    runtime.mkdir(parents=True, exist_ok=True)
    if source.exists():
        for item in source.iterdir():
            if item.is_file():
                (runtime / item.name).write_bytes(item.read_bytes())
    running.write_text(json.dumps({"avd": avd, "pid": os.getpid()}), encoding="utf-8")
    while running.exists():
        time.sleep(0.1)
    disk = _disk(avd)
    for item in runtime.iterdir():
        if item.is_file():
            (disk / item.name).write_bytes(item.read_bytes())
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        return 2
    mode, args = sys.argv[1], sys.argv[2:]
    if mode == "adb":
        return _adb(args)
    if mode == "emulator":
        return _emulator(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
