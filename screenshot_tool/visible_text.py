"""Typed visible-text entries returned by live connector commands."""

import math
from dataclasses import dataclass
from enum import Enum

Bounds = tuple[float, float, float, float]


class VisibleTextKind(str, Enum):
    """Kinds of visible text understood by the screenshot tool."""

    TEXT = "text"
    BUTTON = "button"
    TEXT_FIELD = "text_field"
    SWITCH = "switch"
    CHECKBOX = "checkbox"


@dataclass(frozen=True)
class VisibleTextEntry:
    """One text-bearing or tappable item visible in the app view."""

    text: str
    kind: VisibleTextKind
    enabled: bool
    bounds: Bounds
    label: str | None = None
    hint: str | None = None
    value: str | None = None
    checked: bool | None = None

    def to_json(self) -> dict[str, object]:
        """Serialize the entry, leaving absent optional values out."""
        result: dict[str, object] = {
            "text": self.text,
            "kind": self.kind.value,
            "enabled": self.enabled,
            "bounds": list(self.bounds),
        }
        for name in ("label", "hint", "value", "checked"):
            optional_value = getattr(self, name)
            if optional_value is not None:
                result[name] = optional_value
        return result


def parse_visible_text(value: object) -> tuple[VisibleTextEntry, ...]:
    """Validate visible-text JSON entries and skip kinds this version does not know."""
    if not isinstance(value, list):
        raise ValueError("visible text entries must be a list")
    entries = (_parse_entry(item) for item in value)
    return tuple(entry for entry in entries if entry is not None)


def _parse_entry(item: object) -> VisibleTextEntry | None:
    """Validate one entry; return None when its kind is unknown."""
    if not isinstance(item, dict):
        raise ValueError("visible text entry must be an object")
    kind_value = item.get("kind")
    if not isinstance(kind_value, str):
        raise ValueError("visible text kind must be a string")
    try:
        kind = VisibleTextKind(kind_value)
    except ValueError:
        return None

    text = item.get("text")
    enabled = item.get("enabled")
    if not isinstance(text, str):
        raise ValueError("visible text text must be a string")
    if not isinstance(enabled, bool):
        raise ValueError("visible text enabled must be a boolean")
    bounds = _parse_bounds(item.get("bounds"))
    optional = {name: _parse_optional_text(item, name) for name in ("label", "hint", "value")}
    checked = item.get("checked")
    if "checked" in item and not isinstance(checked, bool):
        raise ValueError("visible text checked must be a boolean")
    return VisibleTextEntry(
        text=text, kind=kind, enabled=enabled, bounds=bounds, checked=checked, **optional
    )


def _parse_bounds(value: object) -> Bounds:
    coordinates = value if isinstance(value, list) else []
    if len(coordinates) != 4 or not all(_is_fraction(item) for item in coordinates):
        raise ValueError("visible text bounds must contain four fractions between 0 and 1")
    left, top, right, bottom = coordinates
    if left > right or top > bottom:
        raise ValueError("visible text bounds must be ordered left, top, right, bottom")
    return (float(left), float(top), float(right), float(bottom))


def _is_fraction(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0 <= value <= 1
    )


def _parse_optional_text(item: dict[str, object], name: str) -> str | None:
    if name not in item:
        return None
    value = item[name]
    if not isinstance(value, str):
        raise ValueError(f"visible text {name} must be a string")
    return value
