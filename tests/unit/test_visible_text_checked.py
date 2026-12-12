"""Tests for the checked state of visible-text switch and checkbox entries."""

import pytest

from screenshot_tool.visible_text import VisibleTextKind, parse_visible_text


def test_visible_text_switch_state_round_trips_as_a_boolean():
    entries = parse_visible_text(
        [
            {
                "text": "Dual-pane browsing",
                "kind": "switch",
                "enabled": True,
                "bounds": [0.1, 0.2, 0.9, 0.3],
                "checked": False,
            }
        ]
    )

    assert entries[0].kind is VisibleTextKind.SWITCH
    assert entries[0].checked is False
    assert entries[0].to_json()["checked"] is False


def test_visible_text_switch_state_is_omitted_for_legacy_entries():
    entry = parse_visible_text(
        [
            {
                "text": "Legacy switch",
                "kind": "switch",
                "enabled": True,
                "bounds": [0, 0, 1, 1],
            }
        ]
    )[0]

    assert entry.checked is None
    assert "checked" not in entry.to_json()


def test_visible_text_checkbox_states_and_empty_labels_round_trip():
    raw_entries = [
        {
            "text": "Checked option",
            "kind": "checkbox",
            "enabled": True,
            "bounds": [0.1, 0.2, 0.9, 0.3],
            "checked": True,
        },
        {
            "text": "Unchecked option",
            "kind": "checkbox",
            "enabled": False,
            "bounds": [0.1, 0.3, 0.9, 0.4],
            "checked": False,
        },
        {
            "text": "Mixed option",
            "kind": "checkbox",
            "enabled": True,
            "bounds": [0.1, 0.4, 0.9, 0.5],
        },
        {
            "text": "",
            "kind": "checkbox",
            "enabled": True,
            "bounds": [0.1, 0.5, 0.9, 0.6],
            "checked": False,
        },
        {
            "text": "",
            "kind": "checkbox",
            "enabled": False,
            "bounds": [0.1, 0.6, 0.9, 0.7],
        },
    ]

    entries = parse_visible_text(raw_entries)

    assert [entry.kind.value for entry in entries] == ["checkbox"] * 5
    assert [entry.checked for entry in entries] == [True, False, None, False, None]
    assert [entry.to_json() for entry in entries] == raw_entries


@pytest.mark.parametrize("kind", ["switch", "checkbox"])
@pytest.mark.parametrize("checked", [None, "false", 0, 1])
def test_parse_visible_text_rejects_non_boolean_checked_state(kind, checked):
    with pytest.raises(ValueError, match="checked"):
        parse_visible_text(
            [
                {
                    "text": "Choice",
                    "kind": kind,
                    "enabled": True,
                    "bounds": [0, 0, 1, 1],
                    "checked": checked,
                }
            ]
        )
