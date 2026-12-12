"""Fake app side of the Flutter machine-protocol test daemon."""

from __future__ import annotations

import base64
import json
import os
import socket
from pathlib import Path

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
                entries: list[dict[str, object]] = [
                    {
                        "text": "Open details",
                        "kind": "button",
                        "enabled": True,
                        "bounds": [0.1, 0.2, 0.8, 0.3],
                    },
                    {
                        "text": "Welcome",
                        "kind": "text",
                        "enabled": True,
                        "bounds": [0.1, 0.1, 0.8, 0.18],
                    },
                    {
                        "text": "Name",
                        "kind": "text_field",
                        "enabled": True,
                        "bounds": [0.1, 0.4, 0.9, 0.5],
                        "label": "Name",
                        "value": "Ada",
                    },
                    {
                        "text": "Dual-pane browsing",
                        "kind": "switch",
                        "enabled": True,
                        "bounds": [0.1, 0.6, 0.9, 0.7],
                        "checked": switch_checked,
                    },
                ]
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
                    "entries": entries
                    + [
                        {
                            "text": "Future control",
                            "kind": "future_control",
                            "enabled": True,
                            "bounds": [0.0, 0.0, 1.0, 1.0],
                        }
                    ],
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
                if android_state and (Path(android_state) / "keyguard").exists():
                    event = {
                        "event": "error",
                        "message": "app is in the background (lifecycle: paused)",
                    }
                    connection.sendall(json.dumps(event).encode() + b"\n")
                    continue
                if (
                    theme is None
                    and section is None
                    and record_id is None
                    and language is None
                    and not gestures
                    and not actions
                    and "full" not in command
                ):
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


