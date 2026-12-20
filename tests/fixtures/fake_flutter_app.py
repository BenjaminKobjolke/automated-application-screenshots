"""Fake app side of the Flutter machine-protocol test daemon."""

from __future__ import annotations

import base64
import json
import os
import socket
from pathlib import Path

from fake_visible_text import UNKNOWN_KIND_ENTRY, known_entries

PNG = base64.b64encode(b"fake-png").decode("ascii")


def app_reader(connection: socket.socket) -> None:
    theme: str | None = None
    section: str | None = None
    record_id: int | None = None
    language: str | None = None
    gestures: list[str] = []
    actions: list[str] = []
    switch_checked = False
    scrolled = False
    with connection, connection.makefile("r", encoding="utf-8") as stream:
        for line in stream:
            command = json.loads(line)
            name = command.get("command")
            command_log = os.environ.get("FLUTTER_FAKE_COMMANDS")
            if command_log:
                with Path(command_log).open("a", encoding="utf-8") as log:
                    log.write(json.dumps(command) + "\n")
            if name == "reset":
                switch_checked = False
                scrolled = False
                reset_log = os.environ.get("FLUTTER_FAKE_RESETS")
                if reset_log:
                    with Path(reset_log).open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(command.get("settings")) + "\n")
                event: dict[str, object] = {"event": "reset_done"}
            elif name == "list_screens":
                event = {
                    "event": "screens",
                    "screens": [
                        {"name": "home"},
                        {"name": "habit_edit", "sections": ["additional_information"]},
                        {"name": "todo_detail", "record_id": "todo id"},
                    ],
                }
            elif name == "set_theme":
                theme = command["theme"]
                event = {"event": "theme_set", "theme": theme}
            elif name == "navigate":
                requested_record_id = command.get("record_id")
                requested_section = command.get("section")
                record_id = None
                language = None
                if requested_record_id is not None and command["screen"] != "todo_detail":
                    event = {
                        "event": "error",
                        "message": f'screen "{command["screen"]}" takes no record id',
                    }
                elif requested_section and not (
                    command["screen"] == "habit_edit"
                    and requested_section == "additional_information"
                ):
                    event = {
                        "event": "error",
                        "message": f"unknown section {requested_section} for {command['screen']}",
                    }
                else:
                    section = requested_section
                    record_id = requested_record_id
                    language = command.get("language")
                    gestures = []
                    actions = []
                    switch_checked = False
                    scrolled = False
                    event = {"event": "navigated", "screen": command["screen"]}
            elif name == "gesture":
                kind = command["kind"]
                requested_screen = command.get("screen")
                requested_section = command.get("section")
                if requested_section and not (
                    requested_screen == "habit_edit"
                    and requested_section == "additional_information"
                ):
                    event = {
                        "event": "error",
                        "message": f"unknown section {requested_section} for {requested_screen}",
                    }
                else:
                    gestures.append(kind)
                    if kind == "drag":
                        scrolled = True
                    event = {"event": "gestured", "kind": kind}
            elif name == "read_text":
                actions.append("read_text")
                entries = known_entries(switch_checked)
                if scrolled:
                    entries.append(
                        {
                            "text": "Below fold item",
                            "kind": "text",
                            "enabled": True,
                            "bounds": [0.1, 0.1, 0.9, 0.2],
                        }
                    )
                event = {
                    "event": "visible_text",
                    "entries": [*entries, UNKNOWN_KIND_ENTRY],
                }
            elif name == "tap_text":
                text = command["text"]
                actions.append(f"tap_text:{text}")
                if text == "Dual-pane browsing":
                    switch_checked = not switch_checked
                    event = {"event": "text_tapped", "text": text}
                elif text not in ("Open details", "Name"):
                    event = {
                        "event": "error",
                        "message": (
                            'no visible text matched; candidates: "Open details", '
                            '"Name", "Dual-pane browsing"'
                        ),
                    }
                else:
                    event = {"event": "text_tapped", "text": text}
            elif name == "tap_key":
                key = command["key"]
                actions.append(f"tap_key:{key}")
                event = {"event": "key_tapped", "key": key}
            elif name == "type_text":
                text = command["text"]
                field = command.get("field")
                actions.append(f"type_text:{text}:{field}")
                event = {"event": "text_typed", "text": text}
            elif name == "press_key":
                key = command["key"]
                actions.append(f"press_key:{key}")
                event = {"event": "key_pressed", "key": key}
            elif name == "screenshot":
                android_state = os.environ.get("FAKE_ANDROID_STATE")
                screenshot_count_file = (
                    Path(android_state) / "screenshot-count" if android_state else None
                )
                screenshot_count = 0
                if screenshot_count_file:
                    try:
                        screenshot_count = int(screenshot_count_file.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        pass
                    screenshot_count_file.write_text(str(screenshot_count + 1), encoding="utf-8")
                inactive_count = int(os.environ.get("FAKE_ANDROID_INACTIVE_SCREENSHOTS", "0"))
                persistent_inactive = os.environ.get("FAKE_ANDROID_PERSISTENT_INACTIVE") == "1"
                if (
                    android_state
                    and (
                        (Path(android_state) / "keyguard").exists()
                        or persistent_inactive
                        or screenshot_count < inactive_count
                    )
                ):
                    event = {
                        "event": "error",
                        "message": "app is in the background (lifecycle: inactive)",
                    }
                    connection.sendall(json.dumps(event).encode() + b"\n")
                    continue
                app_state = (theme, section, record_id, language, gestures, actions)
                untouched = app_state == (None, None, None, None, [], [])
                if untouched and "full" not in command:
                    png = PNG
                else:
                    state = (
                        f"fake-png;theme={theme};section={section};record_id={record_id};"
                        f"language={language};"
                        f"gestures={','.join(gestures)};"
                        f"actions={','.join(actions)};"
                        f"full={command.get('full', False)}"
                    ).encode()
                    png = base64.b64encode(state).decode("ascii")
                event = {"event": "screenshot", "name": command["name"], "png": png}
            else:
                event = {"event": "error", "message": f"unknown command: {name}"}
            connection.sendall(json.dumps(event).encode() + b"\n")
