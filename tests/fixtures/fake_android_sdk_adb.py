"""ADB command behavior for the Android integration-test SDK fake."""

from __future__ import annotations

import json
import os
import sys
import time

from fake_android_sdk_runtime import (
    _active_avd,
    _active_state,
    _avd_name_unreadable,
    _barrier,
    _begin_offline_shutdown,
    _device_state,
    _persist_shutdown_state,
    _running,
    _should_fail,
)
from fake_android_sdk_state import _log, _read_json, _state


def adb(args: list[str]) -> int:
    _log("adb " + " ".join(args))
    if args == ["devices"]:
        _barrier("adb devices")
        if _should_fail("adb devices"):
            print("unreadable inventory", file=sys.stderr)
            return 1
        print("List of devices attached")
        for item in sorted(_running().iterdir()):
            state = _device_state(item.name)
            if state != "absent":
                print(f"{item.name}\t{state}")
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
        if path.exists() and _avd_name_unreadable(serial):
            print("emulator console unavailable", file=sys.stderr)
            return 1
        if path.exists():
            print(_active_avd(serial) or "")
            print("OK")
    elif command == ["wait-for-device"]:
        return 0
    elif command == ["shell", "getprop", "sys.boot_completed"]:
        print("1")
    elif command[:2] == ["shell", "pidof"] or (
        len(command) >= 3 and command[:2] == ["shell", "cat"] and command[2].startswith("/proc/")
    ):
        return _external_app_evidence(serial, command)
    elif command[:3] == ["shell", "monkey", "-p"] and len(command) == 5:
        (state / "foreground").write_text(command[3], encoding="utf-8")
    elif command == ["shell", "dumpsys", "power"]:
        awake = not (state / "asleep").exists()
        print(f"mWakefulness={'Awake' if awake else 'Asleep'}")
    elif command == ["shell", "dumpsys", "window", "policy"]:
        if os.environ.get("FAKE_ANDROID_UNKNOWN_POLICY") == "1":
            print("WINDOW MANAGER POLICY STATE (dumpsys window policy)")
            print("  mDisplayFrozen=false")
            print("  keyguard policy fields unavailable")
        else:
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
        "shell",
        "cmd",
        "package",
        "list",
        "packages",
        "--user",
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
        _persist_shutdown_state(serial)
        unreadable_seconds = os.environ.get("FAKE_ANDROID_KILL_UNREADABLE_SECONDS")
        offline_seconds = os.environ.get("FAKE_ANDROID_KILL_OFFLINE_SECONDS")
        if unreadable_seconds is not None:
            _begin_offline_shutdown(serial, float(unreadable_seconds), state="device")
        elif offline_seconds is None:
            (_running() / serial).unlink(missing_ok=True)
        else:
            _begin_offline_shutdown(serial, float(offline_seconds))
    return 0


def _external_app_evidence(serial: str, command: list[str]) -> int:
    """Expose the per-serial process and socket from one test-owned state file."""
    app = _read_json(_state() / "external-app.json", {})
    if not isinstance(app, dict) or app.get("serial") != serial:
        app = {}
    if command[1] == "pidof":
        if app.get("package") != command[2]:
            return 1
        print(app["pid"])
    elif command[2] == "/proc/net/tcp":
        print("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid")
        if (port := app.get("port")) is not None:
            print(
                f"0: 0100007F:C123 0100007F:{port:04X} 01 00000000:00000000 00:0 0 {app['uid']} 0 42"
            )
    elif app and command[2:] == [f"/proc/{app['pid']}/stat", f"/proc/{app['pid']}/status"]:
        print(f"{app['pid']} (fake app) S " + "0 " * 18 + str(app["start_ticks"]))
        print("Uid:\t" + "\t".join([str(app["uid"])] * 4))
    else:
        print("fake proc file missing", file=sys.stderr)
        return 1
    return 0
