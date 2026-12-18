"""Scripted stand-in for ``xcrun simctl`` used by the iOS simulator tests."""

from __future__ import annotations

import json
import os
import plistlib
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from PIL import Image

PRO_UDID = "DA1AFD58-EA71-4CD6-B246-9C8B1BACB9E0"
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-26-3"


def device(udid: str, name: str, state: str = "Shutdown", available: bool = True) -> dict:
    return {
        "udid": udid,
        "name": name,
        "state": state,
        "isAvailable": available,
        "deviceTypeIdentifier": "com.apple.CoreSimulator.SimDeviceType.iPhone-17-Pro",
    }


class FakeSimctl:
    """Records calls and answers them from a device table and handlers."""

    def __init__(self, devices: dict[str, list[dict]] | None = None) -> None:
        self.devices = (
            devices if devices is not None else {RUNTIME: [device(PRO_UDID, "Media Pro")]}
        )
        self.calls: list[list[str]] = []
        self.handlers: dict[str, Callable[[list[str]], tuple[int, str, str]]] = {}
        self.screenshot_size = (1206, 2622)
        # simctl writes RGBA for --mask=ignored; alpha 255 everywhere on a real display.
        self.screenshot_alpha = 255
        # What the display shows; a fake app sets it when it navigates.
        self.screen_color = (20, 40, 60)
        # Simulator-wide defaults (spawn defaults export/write), as the host inherits them.
        self.global_defaults: dict[str, object] = {
            "AppleLanguages": ["en-DE", "de-DE"],
            "AppleLocale": "en_DE",
        }
        self.content_size = "large"

    def __call__(self, args: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        call = list(args)
        self.calls.append(call)
        code, out, err = self._answer(call)
        return subprocess.CompletedProcess(["xcrun", "simctl", *call], code, out, err)

    def _answer(self, call: list[str]) -> tuple[int, str, str]:
        if call[0] in self.handlers:
            return self.handlers[call[0]](call)
        return self.answer_default(call)

    def answer_default(self, call: list[str]) -> tuple[int, str, str]:
        """The built-in answer, for handlers that only override part of a command."""
        if call[:2] == ["list", "devices"]:
            return 0, json.dumps({"devices": self.devices}), ""
        if call[:2] == ["list", "runtimes"]:
            runtimes = [{"identifier": RUNTIME, "version": "26.3.1", "buildversion": "23D8133"}]
            return 0, json.dumps({"runtimes": runtimes}), ""
        if call[0] == "spawn" and call[2:4] == ["defaults", "export"]:
            return 0, plistlib.dumps(self.global_defaults, fmt=plistlib.FMT_XML).decode(), ""
        if call[0] == "spawn" and call[2:4] == ["defaults", "write"]:
            key = call[5]
            self.global_defaults[key] = call[7:] if call[6:7] == ["-array"] else call[6]
            return 0, "", ""
        if call[0] == "spawn" and call[2:4] == ["defaults", "delete"]:
            found = self.global_defaults.pop(call[5], None) is not None
            return (0, "", "") if found else (1, "", "Domain pair does not exist")
        if call[0] == "ui" and call[2] == "content_size":
            if len(call) == 4:
                self.content_size = call[3]
                return 0, "", ""
            return 0, self.content_size + "\n", ""
        if call[0] == "io" and call[2] == "screenshot":
            color = (*self.screen_color, self.screenshot_alpha)
            Image.new("RGBA", self.screenshot_size, color).save(Path(call[-1]))
            return 0, "Wrote screenshot", ""
        if call[0] == "launch":
            # A live pid: launched simulator apps are host processes checked by pid.
            return 0, f"{call[4]}: {os.getpid()}\n", ""
        return 0, "", ""
