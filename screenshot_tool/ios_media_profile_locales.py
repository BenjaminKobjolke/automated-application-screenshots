"""Parse App Store locale launch settings for media profiles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .ios_media_profile_fields import ProfileError, _object, _text
from .ios_media_slots import STORE_LOCALES


@dataclass(frozen=True)
class MediaLocale:
    """One App Store locale and how the app is launched in it."""

    store_locale: str  # App Store id, e.g. "de-DE"
    language: str  # -AppleLanguages value, e.g. "de"
    region: str  # -AppleLocale value, e.g. "de_DE"

    @property
    def launch_args(self) -> tuple[str, ...]:
        """Simulator launch arguments that set the app's system language and region."""
        return ("-AppleLanguages", f"({self.language})", "-AppleLocale", self.region)


def _locales(data: dict[str, Any]) -> tuple[MediaLocale, ...]:
    raw = _object(data, "locales")
    if not raw:
        raise ProfileError("locales must name at least one App Store locale")
    locales = []
    for store_locale, launch in raw.items():
        if store_locale not in STORE_LOCALES:
            raise ProfileError(f"locale {store_locale!r} is not an App Store Connect locale id")
        if not isinstance(launch, dict):
            raise ProfileError(f"locales.{store_locale} must be an object")
        where = f"locales.{store_locale}."
        locales.append(
            MediaLocale(
                store_locale, _text(launch, "language", where), _text(launch, "region", where)
            )
        )
    return tuple(locales)
