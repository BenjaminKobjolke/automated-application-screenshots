"""Build emulator child environments without a confirmed FMAN runtime."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath

_PATH_LIST_KEYS = frozenset(
    {"path", "qt_plugin_path", "qt_qpa_platform_plugin_path", "qml2_import_path", "pythonpath"}
)
_SCALAR_PATH_KEYS = frozenset(
    {"qt_qpa_platform_plugin_path", "qt_qpa_fontdir", "pythonhome", "pythonpath"}
)
_SEPARATOR = re.compile(r"[;,]")


def _normalized_path(value: str, windows: bool) -> str:
    cleaned = value.strip().strip('"').strip("'")
    if windows:
        return str(PureWindowsPath(cleaned)).replace("/", "\\").rstrip("\\").casefold()
    return os.path.normcase(os.path.abspath(os.path.expandvars(cleaned))).rstrip(os.sep)


def _is_within(path: str, root: str, windows: bool) -> bool:
    candidate = _normalized_path(path, windows)
    base = _normalized_path(root, windows)
    return candidate == base or candidate.startswith(base + ("\\" if windows else os.sep))


def _bundle_root(path: str, windows: bool) -> str | None:
    raw = path.strip().strip('"').strip("'")
    local_path = Path(raw)
    if local_path.exists():
        candidate_path = local_path
        for root_path in (candidate_path, *candidate_path.parents):
            if (root_path / "fman.exe").is_file() and (root_path / "_internal").is_dir():
                return str(root_path)
    candidate = PureWindowsPath(raw) if windows else Path(raw)
    parts = candidate.parts
    for index in range(len(parts), 0, -1):
        root = str(type(candidate)(*parts[:index]))
        executable = type(candidate)(root) / "fman.exe"
        internal = type(candidate)(root) / "_internal"
        if windows:
            # Windows paths from another host cannot be checked against its filesystem.
            continue
        if executable.is_file() and internal.is_dir():
            return root
    return None


def build_emulator_environment(
    environ: Mapping[str, str],
    dll_directory: str | None = None,
    frozen_runtime_root: str | None = None,
    *,
    platform: str | None = None,
) -> dict[str, str]:
    """Return a cleaned copy, removing only paths inside verified FMAN bundles."""
    windows = (platform or os.name) == "nt" or platform == "win32"
    result = dict(environ)
    if not windows:
        return result

    roots: set[str] = set()
    values = [dll_directory or "", frozen_runtime_root or ""]
    values.extend(value for key, value in environ.items() if key.casefold() in _PATH_LIST_KEYS)
    for value in values:
        for item in _SEPARATOR.split(value):
            root = _bundle_root(item, windows=True) if item else None
            if root:
                roots.add(root)
    if not roots:
        return result

    for key, value in environ.items():
        folded = key.casefold()
        if folded in _PATH_LIST_KEYS:
            entries = _SEPARATOR.split(value)
            kept = [entry for entry in entries if entry and not any(_is_within(entry, root, True) for root in roots)]
            if len(kept) != len([entry for entry in entries if entry]):
                if kept:
                    result[key] = ";".join(kept)
                else:
                    result.pop(key, None)
        elif folded in _SCALAR_PATH_KEYS and any(_is_within(value, root, True) for root in roots):
            result.pop(key, None)
    return result
