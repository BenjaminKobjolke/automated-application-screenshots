"""Tiny adb and emulator stand-in for Android live-session integration tests."""

from __future__ import annotations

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
        print("List of devices attached")
        for item in sorted(_running().iterdir()):
            print(f"{item.name}\tdevice")
        return 0

    if len(args) < 3 or args[0] != "-s":
        return 0
    serial = args[1]
    command = args[2:]
    state = _state()
    if command == ["emu", "avd", "name"]:
        path = _running() / serial
        if path.exists():
            print(path.read_text(encoding="utf-8"))
        print("OK")
    elif command == ["wait-for-device"]:
        return 0
    elif command == ["shell", "getprop", "sys.boot_completed"]:
        print("1")
    elif len(command) == 5 and command[:2] == ["shell", "monkey"] and command[2] == "-p":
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
    serial_number = next(
        number for number in range(5554, 10000, 2)
        if not (_running() / f"emulator-{number}").exists()
    )
    serial = f"emulator-{serial_number}"
    running = _running() / serial
    _log(f"start {avd} {serial}")
    running.write_text(avd, encoding="utf-8")
    while running.exists():
        time.sleep(0.1)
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
