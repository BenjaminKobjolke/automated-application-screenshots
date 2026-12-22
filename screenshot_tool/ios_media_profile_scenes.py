"""Validate store-media screenshot scenes against the selected locales."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from .ios_media_profile_fields import ProfileError, _lists_text, _object, _text
from .ios_media_profile_types import MediaScene

if TYPE_CHECKING:
    from .ios_media_profile import MediaLocale
from .ios_media_slots import MAX_FILES_PER_SET

_SCENE_NAME = re.compile(r"^[0-9]{2}-[a-z0-9]+(?:-[a-z0-9]+)*$")


def _scenes(data: dict[str, Any], locales: tuple[MediaLocale, ...]) -> tuple[MediaScene, ...]:
    raw = data.get("scenes")
    if not isinstance(raw, list) or not raw:
        raise ProfileError("scenes must be a non-empty list")
    if len(raw) > MAX_FILES_PER_SET:
        raise ProfileError(f"at most {MAX_FILES_PER_SET} scenes fit one App Store set")
    scenes: list[MediaScene] = []
    for index, item in enumerate(raw):
        where = f"scenes[{index}]."
        if not isinstance(item, dict):
            raise ProfileError(f"{where[:-1]} must be an object")
        name = _text(item, "name", where)
        if not _SCENE_NAME.match(name):
            raise ProfileError(f"{where}name {name!r} must look like '01-home'")
        if any(scene.name == name for scene in scenes):
            raise ProfileError(f"scene {name} is listed twice")
        scenes.append(
            MediaScene(
                name=name,
                screen=_text(item, "screen", where),
                expected_text=_expected_text(item, where, locales),
                section=item.get("section"),
            )
        )
    return tuple(scenes)


def _expected_text(
    item: dict[str, Any], where: str, locales: tuple[MediaLocale, ...]
) -> dict[str, tuple[str, ...]]:
    """Every scene must prove its content in every locale: frame checks alone miss error screens."""
    raw = _object(item, "expected_text", where=where)
    expected: dict[str, tuple[str, ...]] = {}
    for locale in locales:
        texts = raw.get(locale.store_locale)
        if not _lists_text(texts):
            raise ProfileError(
                f"{where}expected_text.{locale.store_locale} must list visible text for that locale"
            )
        expected[locale.store_locale] = tuple(texts)
    return expected
