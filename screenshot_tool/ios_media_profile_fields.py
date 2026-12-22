"""Field validators for store-media profiles (kept apart to keep the loader short)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, TypeGuard

_APPEARANCES = ("light", "dark")
# The updater's sets.json schema: an app version, no path separators.
_VERSION = re.compile(r"^[0-9]+(?:\.[0-9]+){1,2}$")
# Dynamic Type categories as ``simctl ui <device> content_size`` names them.
CONTENT_SIZES = (
    "extra-small",
    "small",
    "medium",
    "large",
    "extra-large",
    "extra-extra-large",
    "extra-extra-extra-large",
    "accessibility-medium",
    "accessibility-large",
    "accessibility-extra-large",
    "accessibility-extra-extra-large",
    "accessibility-extra-extra-extra-large",
)


class ProfileError(ValueError):
    """The profile is missing something or contradicts the media contract."""


def _object(
    data: Mapping[str, Any], key: str, where: str = "", required: bool = True
) -> dict[str, Any]:
    value = data.get(key)
    if value is None and not required:
        return {}
    if not isinstance(value, dict):
        raise ProfileError(f"{where}{key} must be an object")
    return value


def _text(data: Mapping[str, Any], key: str, where: str = "") -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ProfileError(f"{where}{key} must be a non-empty string")
    return value


def _is_number(value: Any) -> TypeGuard[float]:
    """Whether a JSON value is a number; JSON booleans are Python ints, so exclude them."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _lists_text(value: Any) -> TypeGuard[list[str]]:
    """Whether a JSON value is a non-empty list of non-blank strings."""
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(text, str) and text.strip() for text in value)
    )


def _positive(value: Any, name: str) -> float:
    if not _is_number(value) or value <= 0:
        raise ProfileError(f"{name} must be a positive number of seconds")
    return float(value)


# Names Xcode gives its default simulators; a prefix matching them could select a
# developer's everyday simulator, whose app data a batch would delete.
_DEFAULT_NAME_STARTS = ("iPhone", "iPad", "Apple")


def _prefix(value: Any) -> str:
    if not isinstance(value, str) or len(value.strip()) < 4:
        raise ProfileError("dedicated_simulator_prefix must name media simulators (4+ characters)")
    if any(start.startswith(value) or value.startswith(start) for start in _DEFAULT_NAME_STARTS):
        raise ProfileError(
            "dedicated_simulator_prefix must not match default simulator names "
            "(iPhone…, iPad…); use a name only media simulators carry"
        )
    return value


def _version(value: Any) -> str:
    if not isinstance(value, str) or not _VERSION.match(value):
        raise ProfileError("version must be an app version such as 1.0.0")
    return value


def _port(value: Any) -> int:
    is_integer = isinstance(value, int) and not isinstance(value, bool)
    if not is_integer or not 1 <= value <= 65535:
        raise ProfileError("port must be the AUTOMATION_HOST port built into the app (1-65535)")
    return value


def _appearance(value: Any) -> str:
    if value not in _APPEARANCES:
        raise ProfileError("appearance must be 'light' or 'dark'")
    return str(value)


def _optional_text(data: Mapping[str, Any], key: str, where: str = "") -> str | None:
    if data.get(key) is None:
        return None
    return _text(data, key, where)


def _content_size(value: Any) -> str:
    if value not in CONTENT_SIZES:
        raise ProfileError(f"content_size must be one of: {', '.join(CONTENT_SIZES)}")
    return str(value)
