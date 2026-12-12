"""Live input command round trips through the fake Flutter app."""

from __future__ import annotations

from pathlib import Path

import pytest

from screenshot_tool.live_cli import LiveCLI
from screenshot_tool.live_input import InputKind, parse_input_request
from screenshot_tool.live_session import LiveError
from screenshot_tool.live_types import ShotRequest
from tests.fixtures.fake_visible_text import known_entries


def test_live_input_commands_round_trip_and_record_actions(live_session, tmp_path: Path):
    live_session.start()

    visible_text = live_session.send_input(parse_input_request(InputKind.READ_TEXT, {}))
    tapped_text = live_session.send_input(
        parse_input_request(InputKind.TAP_TEXT, {"text": "Open details"})
    )
    tapped_key = live_session.send_input(
        parse_input_request(InputKind.TAP_KEY, {"key": "details_button"})
    )
    typed_text = live_session.send_input(
        parse_input_request(InputKind.TYPE_TEXT, {"text": "hello", "field": "Name"})
    )
    pressed_key = live_session.send_input(
        parse_input_request(InputKind.PRESS_KEY, {"key": "shift_tab"})
    )

    assert visible_text.event == "visible_text"
    assert tapped_text.event == "text_tapped"
    assert tapped_key.event == "key_tapped"
    assert typed_text.event == "text_typed"
    assert pressed_key.event == "key_pressed"

    screenshot = live_session.shot(ShotRequest(screen=None, out=tmp_path / "current.png"))
    state = screenshot.read_bytes().decode()
    assert "read_text" in state
    assert "tap_text:Open details" in state
    assert "tap_key:details_button" in state
    assert "type_text:hello:Name" in state
    assert "press_key:shift_tab" in state


def test_read_text_returns_typed_known_entries_and_skips_unknown_kind(live_session):
    live_session.start()

    event = live_session.send_input(parse_input_request(InputKind.READ_TEXT, {}))

    assert event.entries is not None
    assert len(event.entries) == 8
    assert event.entries[0].text == "Open details"
    assert event.entries[0].kind.value == "button"
    assert event.entries[1].text == "Welcome"
    assert event.entries[1].kind.value == "text"
    assert event.entries[2].text == "Name"
    assert event.entries[2].kind.value == "text_field"
    assert event.entries[2].label == "Name"
    assert event.entries[2].value == "Ada"
    assert event.entries[3].kind.value == "switch"
    assert event.entries[3].checked is False
    assert [entry.kind.value for entry in event.entries[4:]] == ["checkbox"] * 4


def test_read_text_cli_reply_preserves_checkbox_entries_and_existing_shapes(live_session):
    cli = LiveCLI(live_session)
    start = cli.respond('{"command":"start","id":"start-request"}')

    assert start.response["ok"] is True
    assert start.response["id"] == "start-request"

    reply = cli.respond('{"command":"read_text","id":"checkbox-request"}')

    assert reply.response["ok"] is True
    assert reply.response["id"] == "checkbox-request"
    entries = reply.response["entries"]
    assert entries == known_entries(switch_checked=False)
    checkboxes = [entry for entry in entries if entry["kind"] == "checkbox"]
    assert [(entry["text"], entry.get("checked")) for entry in checkboxes] == [
        ("Checked option", True),
        ("Unchecked option", False),
        ("Mixed option", None),
        ("", True),
    ]
    assert "checked" not in checkboxes[2]


def test_read_text_reports_switch_state_before_and_after_toggle(live_session):
    live_session.start()

    before = live_session.send_input(parse_input_request(InputKind.READ_TEXT, {}))
    assert before.entries is not None
    switch_before = next(entry for entry in before.entries if entry.kind.value == "switch")
    assert switch_before.text == "Dual-pane browsing"
    assert switch_before.checked is False

    live_session.send_input(
        parse_input_request(InputKind.TAP_TEXT, {"text": "Dual-pane browsing"})
    )
    after = live_session.send_input(parse_input_request(InputKind.READ_TEXT, {}))
    assert after.entries is not None
    switch_after = next(entry for entry in after.entries if entry.kind.value == "switch")

    assert switch_after.checked is True


def test_missing_text_error_names_candidates_and_session_remains_usable(live_session):
    live_session.start()

    with pytest.raises(LiveError, match="Open details"):
        live_session.send_input(
            parse_input_request(InputKind.TAP_TEXT, {"text": "missing"})
        )

    assert tuple(screen.name for screen in live_session.screens()) == (
        "home",
        "habit_edit",
        "todo_detail",
    )
