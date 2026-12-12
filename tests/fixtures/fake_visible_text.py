"""Visible-text entries the fake Flutter app reports for ``read_text``."""

from __future__ import annotations

UNKNOWN_KIND_ENTRY: dict[str, object] = {
    "text": "Future control",
    "kind": "future_control",
    "enabled": True,
    "bounds": [0.0, 0.0, 1.0, 1.0],
}


def known_entries(switch_checked: bool) -> list[dict[str, object]]:
    """Return one entry per kind and checkbox state the screenshot tool understands."""
    return [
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
        {
            "text": "Checked option",
            "kind": "checkbox",
            "enabled": True,
            "bounds": [0.1, 0.7, 0.9, 0.8],
            "checked": True,
        },
        {
            "text": "Unchecked option",
            "kind": "checkbox",
            "enabled": False,
            "bounds": [0.1, 0.8, 0.9, 0.9],
            "checked": False,
        },
        {
            "text": "Mixed option",
            "kind": "checkbox",
            "enabled": True,
            "bounds": [0.1, 0.9, 0.9, 1.0],
        },
        {
            "text": "",
            "kind": "checkbox",
            "enabled": True,
            "bounds": [0.0, 0.7, 0.1, 0.8],
            "checked": True,
        },
    ]
