"""The scripted interaction an App Preview records, read from the profile's ``app_preview``.

The app is opened on ``start`` (a connector navigation, before recording starts); after
that every step is a real input the user could make: tapping visible text or a keyed
widget, typing, pressing a key, or waiting. A step may name text that must then be
visible, so an action that silently did nothing fails the recording.

Example::

    "app_preview": {
      "start": "home",
      "poster_seconds": 5,
      "steps": [
        {"do": "wait", "seconds": 3},
        {"do": "tap_text", "text": {"en-US": "Morning walk", "de-DE": "Morgenspaziergang"},
         "expect": {"en-US": ["Change status"], "de-DE": ["Status ändern"]}},
        {"do": "tap_text", "text": {"en-US": "Close", "de-DE": "Schließen"},
         "index": {"en-US": 0, "de-DE": 1}}
      ]

``index`` picks among several matching controls; give it per locale when a label repeats in
only one language.
    }
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .ios_media_profile_fields import ProfileError
from .live_input import InputKind, InputRequest, PressKey, TextMatch

_ACTIONS = ("wait", "tap_text", "tap_key", "type_text", "press_key")
_STEP_KEYS = {"do", "seconds", "text", "match", "index", "key", "field", "expect"}


@dataclass(frozen=True)
class PreviewStep:
    """One user-visible action of the preview."""

    action: str
    seconds: float = 0.0
    text: Mapping[str, str] | None = None  # per store locale
    match: str | None = None
    index: Mapping[str, int] | None = None  # per store locale
    key: str | None = None
    field: Mapping[str, str] | None = None
    expect: Mapping[str, tuple[str, ...]] | None = None

    def request(self, locale: str) -> InputRequest | None:
        """The connector input for ``locale`` (``None`` for a wait)."""
        if self.action == "wait":
            return None
        kind = InputKind(self.action)
        return InputRequest(
            kind=kind,
            text=self.text[locale] if self.text else None,
            match=TextMatch(self.match) if self.match else None,
            index=self.index[locale] if self.index else None,
            key=PressKey(self.key) if kind is InputKind.PRESS_KEY and self.key else self.key,
            field=self.field[locale] if self.field else None,
        )


@dataclass(frozen=True)
class PreviewScript:
    """Where the preview starts and what it does."""

    start: str
    steps: tuple[PreviewStep, ...]
    poster_seconds: float


def parse_preview(raw: Any, locales: Sequence[str]) -> PreviewScript | None:
    """Validate the profile's ``app_preview`` section (absent: ``None``)."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("start"), str):
        raise ProfileError("app_preview needs a start screen and steps")
    steps_raw = raw.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        raise ProfileError("app_preview.steps must be a non-empty list")
    steps = tuple(_step(item, index, locales) for index, item in enumerate(steps_raw))
    if all(step.action == "wait" for step in steps):
        raise ProfileError("app_preview must contain real interaction, not only waits")
    poster = raw.get("poster_seconds", 5)
    if isinstance(poster, bool) or not isinstance(poster, (int, float)) or poster < 0:
        raise ProfileError("app_preview.poster_seconds must be a number of seconds")
    return PreviewScript(raw["start"], steps, float(poster))


def _step(item: Any, index: int, locales: Sequence[str]) -> PreviewStep:
    where = f"app_preview.steps[{index}]"
    if not isinstance(item, dict) or item.get("do") not in _ACTIONS:
        raise ProfileError(f"{where}.do must be one of: {', '.join(_ACTIONS)}")
    unknown = sorted(set(item) - _STEP_KEYS)
    if unknown:
        raise ProfileError(f"{where}: unknown keys {', '.join(unknown)}")
    action = item["do"]
    if action == "wait":
        seconds = item.get("seconds")
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds <= 0:
            raise ProfileError(f"{where}.seconds must be a positive number")
        return PreviewStep(action, seconds=float(seconds))
    text = _localized(item.get("text"), f"{where}.text", locales) if "text" in item else None
    if action in ("tap_text", "type_text") and text is None:
        raise ProfileError(f"{where}.text must give the text per locale")
    if action in ("tap_key", "press_key") and not isinstance(item.get("key"), str):
        raise ProfileError(f"{where}.key must be a string")
    if action == "press_key" and item["key"] not in {key.value for key in PressKey}:
        raise ProfileError(f"{where}.key must be one of: {', '.join(k.value for k in PressKey)}")
    if item.get("match") not in (None, "exact", "contains"):
        raise ProfileError(f"{where}.match must be exact or contains")
    field = _localized(item.get("field"), f"{where}.field", locales) if "field" in item else None
    return PreviewStep(
        action,
        text=text,
        match=item.get("match"),
        index=_index(item.get("index"), f"{where}.index", locales),
        key=item.get("key"),
        field=field,
        expect=_expect(item.get("expect"), where, locales),
    )


def _localized(value: Any, where: str, locales: Sequence[str]) -> dict[str, str]:
    if not isinstance(value, dict) or any(
        not isinstance(value.get(locale), str) or not value[locale] for locale in locales
    ):
        raise ProfileError(f"{where} must give a text for every locale ({', '.join(locales)})")
    return {locale: value[locale] for locale in locales}


def _index(value: Any, where: str, locales: Sequence[str]) -> dict[str, int] | None:
    """One match index for every locale, or one per locale (labels can repeat in one language)."""
    if value is None:
        return None
    per_locale = value if isinstance(value, dict) else {locale: value for locale in locales}
    if set(per_locale) != set(locales) or any(
        isinstance(n, bool) or not isinstance(n, int) or n < 0 for n in per_locale.values()
    ):
        raise ProfileError(f"{where} must be a number from 0, or one for every locale")
    return {locale: per_locale[locale] for locale in locales}


def _expect(value: Any, where: str, locales: Sequence[str]) -> dict[str, tuple[str, ...]] | None:
    if value is None:
        return None
    if not isinstance(value, dict) or any(
        not isinstance(value.get(locale), list) or not value[locale] for locale in locales
    ):
        raise ProfileError(f"{where}.expect must list visible text for every locale")
    return {locale: tuple(value[locale]) for locale in locales}
