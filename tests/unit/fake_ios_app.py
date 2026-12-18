"""Scripted connector peer standing in for an app launched on the simulator."""

from __future__ import annotations

import base64
import io
import json
import socket
import threading
from dataclasses import dataclass, field

from PIL import Image


def png(color: tuple[int, int, int], size: tuple[int, int] = (402, 874)) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


@dataclass
class FakeIosApp:
    """Connects to the tool and answers live commands like the connector would."""

    port: int
    frame_color: tuple[int, int, int] = (20, 40, 60)
    visible_text: list[str] = field(default_factory=lambda: ["Morning walk", "Today"])
    commands: list[dict] = field(default_factory=list)
    # When set, each screen draws its own color and the simulator display follows it.
    screen_colors: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    display: object | None = None  # a FakeSimctl whose screen_color is kept in step
    # Tapping a visible text replaces the visible text with this list (a new screen).
    on_tap: dict[str, list[str]] = field(default_factory=dict)

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self._run, daemon=True)
        thread.start()
        return thread

    def _run(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as conn:
            stream = conn.makefile("r", encoding="utf-8")
            for line in stream:
                command = json.loads(line)
                self.commands.append(command)
                conn.sendall((json.dumps(self._answer(command)) + "\n").encode("utf-8"))

    def _answer(self, command: dict) -> dict:
        name = command["command"]
        if name == "reset":
            return {"event": "reset_done"}
        if name == "list_screens":
            return {"event": "screens", "screens": [{"name": "home"}, {"name": "habit_edit"}]}
        if name == "navigate":
            if command["screen"] in self.screen_colors:
                self.frame_color = self.screen_colors[command["screen"]]
                if self.display is not None:
                    self.display.screen_color = self.frame_color  # type: ignore[attr-defined]
            return {"event": "navigated", "screen": command["screen"]}
        if name == "read_text":
            entries = [
                {"text": text, "kind": "text", "enabled": True, "bounds": [0.1, 0.1, 0.5, 0.2]}
                for text in self.visible_text
            ]
            return {"event": "visible_text", "entries": entries}
        if name == "tap_text":
            if command["text"] not in self.visible_text:
                return {"event": "error", "message": f"no visible text {command['text']!r}"}
            self.visible_text = list(self.on_tap.get(command["text"], self.visible_text))
            return {"event": "text_tapped", "text": command["text"]}
        if name == "screenshot":
            return {"event": "screenshot", "name": command["name"], "png": png(self.frame_color)}
        return {"event": "error", "message": f"unknown command {name}"}
