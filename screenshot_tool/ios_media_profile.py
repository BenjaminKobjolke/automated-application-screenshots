"""Load and validate an iOS store-media profile (which app, locales, devices and scenes).

A profile is committed with the app, so it holds no machine paths: the app bundle is
relative to the profile file, and simulators are named, never "booted". Machine-specific
choices (another simulator, another bundle) are command-line overrides.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .ios_media_slots import MAX_FILES_PER_SET, SLOT_SIZES, STORE_LOCALES

_SCENE_NAME = re.compile(r"^[0-9]{2}-[a-z0-9]+(?:-[a-z0-9]+)*$")
_APPEARANCES = ("light", "dark")
# The updater's sets.json schema: an app version, no path separators.
_VERSION = re.compile(r"^[0-9]+(?:\.[0-9]+){1,2}$")
_KEYS = {
    "schema",
    "app",
    "version",
    "port",
    "status_bar_time",
    "appearance",
    "locales",
    "devices",
    "dedicated_simulator_prefix",
    "scenes",
}


class ProfileError(ValueError):
    """The profile is missing something or contradicts the media contract."""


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


@dataclass(frozen=True)
class MediaDevice:
    """One App Store screenshot slot and the dedicated simulator that fills it."""

    slot: str
    simulator: str


@dataclass(frozen=True)
class MediaScene:
    """One store screenshot: the app screen and the text that proves it is showing."""

    name: str  # file stem and order, e.g. "01-home"
    screen: str
    expected_text: Mapping[str, tuple[str, ...]]
    section: str | None = None


@dataclass(frozen=True)
class MediaProfile:
    """Everything a batch needs to capture, validate and export store media."""

    source: Path
    app_bundle: Path
    bundle_id: str
    app_settings: Mapping[str, Any]
    connect_timeout: float
    version: str
    port: int
    # Every batch uninstalls the app (and its data) on its simulators, so only simulators
    # whose name starts with this prefix, created for media, are used.
    dedicated_simulator_prefix: str
    status_bar_time: str
    appearance: str
    locales: tuple[MediaLocale, ...]
    devices: tuple[MediaDevice, ...]
    scenes: tuple[MediaScene, ...] = field(default=())

    def device(self, slot: str) -> MediaDevice:
        """Return the device for ``slot``."""
        for device in self.devices:
            if device.slot == slot:
                return device
        raise ProfileError(f"slot {slot} is not in the profile")


def load_profile(
    path: Path,
    simulators: Mapping[str, str] | None = None,
    app_bundle: Path | None = None,
) -> MediaProfile:
    """Read ``path``; ``simulators`` (slot to name/UDID) and ``app_bundle`` override it."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ProfileError(f"cannot read profile {path}: {error}") from error
    if not isinstance(data, dict):
        raise ProfileError("profile must be a JSON object")
    unknown = sorted(set(data) - _KEYS)
    if unknown:
        raise ProfileError(f"unknown profile keys: {', '.join(unknown)}")
    if data.get("schema") != 1:
        raise ProfileError("profile schema must be 1")
    app = _object(data, "app")
    locales = _locales(data)
    devices = _devices(data, simulators or {})
    bundle = Path(_text(app, "app_bundle", "app."))
    if bundle.is_absolute():
        raise ProfileError("app.app_bundle must be relative to the profile (no machine paths)")
    return MediaProfile(
        source=path.resolve(),
        app_bundle=app_bundle or (path.parent / bundle).resolve(),
        bundle_id=_text(app, "bundle_id", "app."),
        app_settings=_object(app, "app_settings", required=False),
        connect_timeout=_positive(app.get("connect_timeout", 240), "app.connect_timeout"),
        version=_version(data.get("version")),
        dedicated_simulator_prefix=_prefix(data.get("dedicated_simulator_prefix")),
        port=_port(data.get("port")),
        status_bar_time=str(data.get("status_bar_time", "9:41")),
        appearance=_appearance(data.get("appearance", "light")),
        locales=locales,
        devices=devices,
        scenes=_scenes(data, locales),
    )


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


def _devices(data: dict[str, Any], overrides: Mapping[str, str]) -> tuple[MediaDevice, ...]:
    raw = _object(data, "devices")
    if not raw:
        raise ProfileError("devices must name at least one screenshot slot")
    unknown = sorted(set(overrides) - set(raw))
    if unknown:
        raise ProfileError(
            f"simulator override for a slot not in the profile: {', '.join(unknown)}"
        )
    devices = []
    for slot, device in raw.items():
        if slot not in SLOT_SIZES:
            raise ProfileError(f"unsupported slot {slot}; known: {', '.join(SLOT_SIZES)}")
        if not isinstance(device, dict):
            raise ProfileError(f"devices.{slot} must be an object")
        simulator = overrides.get(slot) or _text(device, "simulator", f"devices.{slot}.")
        if simulator.strip().lower() == "booted":
            raise ProfileError(f"devices.{slot}: name a dedicated simulator, not 'booted'")
        devices.append(MediaDevice(slot, simulator))
    return tuple(devices)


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
        if (
            not isinstance(texts, list)
            or not texts
            or not all(isinstance(text, str) and text.strip() for text in texts)
        ):
            raise ProfileError(
                f"{where}expected_text.{locale.store_locale} must list visible text for that locale"
            )
        expected[locale.store_locale] = tuple(texts)
    return expected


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


def _positive(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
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
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ProfileError("port must be the AUTOMATION_HOST port built into the app (1-65535)")
    return value


def _appearance(value: Any) -> str:
    if value not in _APPEARANCES:
        raise ProfileError("appearance must be 'light' or 'dark'")
    return str(value)
