"""Load and validate an iOS store-media profile (which app, locales, devices and scenes).

A profile is committed with the app, so it holds no machine paths: the app bundle is
relative to the profile file, and simulators are named, never "booted". Machine-specific
choices (another simulator, another bundle) are command-line overrides.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

from .ios_app_diagnostics import diagnostics_path
from .ios_media_preview_script import PreviewScript, parse_preview
from .ios_media_profile_fields import (
    ProfileError,
    _appearance,
    _content_size,
    _object,
    _optional_text,
    _port,
    _positive,
    _prefix,
    _text,
    _version,
)
from .ios_media_profile_locales import MediaLocale, _locales
from .ios_media_profile_scenes import _scenes
from .ios_media_profile_types import MediaScene
from .ios_media_slots import SLOT_SIZES

__all__ = [
    "MediaDevice",
    "MediaLocale",
    "MediaProfile",
    "MediaScene",
    "ProfileError",
    "load_profile",
]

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
    "content_size",
    "fixture_revision",
    "app_preview",
}


@dataclass(frozen=True)
class MediaDevice:
    """One App Store screenshot slot and the dedicated simulator that fills it."""

    slot: str
    simulator: str
    # Expected simulator model and iOS version; a matching name with another model or
    # runtime is refused before anything is installed.
    device_type: str | None = None  # simctl device type id or its last part, e.g. iPhone-17-Pro
    runtime: str | None = None  # e.g. "26.3"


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
    content_size: str  # Dynamic Type category as simctl names it, e.g. "large"
    # Container-relative log the app writes (see ios_app_diagnostics), or None.
    diagnostics_log: str | None
    fixture_revision: str | None  # the app fixture's data revision, recorded per run
    app_preview: PreviewScript | None  # the interaction an App Preview records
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
    if bundle.anchor or PureWindowsPath(bundle).anchor:
        raise ProfileError("app.app_bundle must be relative to the profile (no machine paths)")
    return MediaProfile(
        source=path.resolve(),
        app_bundle=(app_bundle or path.parent / bundle).resolve(),
        bundle_id=_text(app, "bundle_id", "app."),
        app_settings=_object(app, "app_settings", required=False),
        connect_timeout=_positive(app.get("connect_timeout", 240), "app.connect_timeout"),
        version=_version(data.get("version")),
        dedicated_simulator_prefix=_prefix(data.get("dedicated_simulator_prefix")),
        port=_port(data.get("port")),
        status_bar_time=str(data.get("status_bar_time", "9:41")),
        appearance=_appearance(data.get("appearance", "light")),
        content_size=_content_size(data.get("content_size", "large")),
        diagnostics_log=_diagnostics(app),
        fixture_revision=_optional_text(data, "fixture_revision"),
        app_preview=parse_preview(data.get("app_preview"), [x.store_locale for x in locales]),
        locales=locales,
        devices=devices,
        scenes=_scenes(data, locales),
    )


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
        where = f"devices.{slot}."
        devices.append(
            MediaDevice(
                slot,
                simulator,
                _optional_text(device, "device_type", where),
                _optional_text(device, "runtime", where),
            )
        )
    return tuple(devices)


def _diagnostics(app: dict[str, Any]) -> str | None:
    try:
        return diagnostics_path(_optional_text(app, "diagnostics_log", "app."))
    except ValueError as error:
        raise ProfileError(str(error)) from error
