"""Identity of a built ``.app`` bundle: what it is and exactly which build."""

from __future__ import annotations

import hashlib
import plistlib
from dataclasses import dataclass
from pathlib import Path


class AppBundleError(ValueError):
    """The bundle is missing or its Info.plist cannot be read."""


@dataclass(frozen=True)
class AppBundleInfo:
    """Fields of Info.plist that matter for media, plus a hash of the executable."""

    bundle_id: str
    version: str
    build: str
    platforms: tuple[str, ...]
    content_sha256: str  # every file of the bundle except its code signature

    @property
    def is_simulator_build(self) -> bool:
        """Whether the bundle runs on the iOS Simulator."""
        return "iPhoneSimulator" in self.platforms

    @property
    def identity(self) -> str:
        """Changes whenever the app is rebuilt, so captures of two builds never mix.

        A Flutter debug ``Runner`` is a stub; Dart code and assets live in
        ``Frameworks/App.framework`` and native code in ``Runner.debug.dylib``, so the
        whole bundle is hashed, not just the executable.
        """
        return f"{self.version} ({self.build}) {self.content_sha256[:16]}"


def read_app_bundle(bundle: Path) -> AppBundleInfo:
    """Read ``bundle``'s Info.plist and hash its executable."""
    info = bundle / "Info.plist"
    try:
        with info.open("rb") as handle:
            plist = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException) as error:
        raise AppBundleError(f"{bundle.name}: no readable Info.plist ({error})") from error
    executable = bundle / str(plist.get("CFBundleExecutable", ""))
    if not plist.get("CFBundleExecutable") or not executable.is_file():
        raise AppBundleError(f"{bundle.name}: executable named in Info.plist is missing")
    return AppBundleInfo(
        bundle_id=str(plist.get("CFBundleIdentifier", "")),
        version=str(plist.get("CFBundleShortVersionString", "")),
        build=str(plist.get("CFBundleVersion", "")),
        platforms=tuple(plist.get("CFBundleSupportedPlatforms", [])),
        content_sha256=_content_sha256(bundle),
    )


def _content_sha256(bundle: Path) -> str:
    """Hash of every file's relative path and bytes, in a stable order."""
    digest = hashlib.sha256()
    files = sorted(
        p
        for p in bundle.rglob("*")
        if p.is_file() and "_CodeSignature" not in p.relative_to(bundle).parts
    )
    for path in files:
        name = path.relative_to(bundle).as_posix().encode("utf-8")
        digest.update(len(name).to_bytes(4, "big") + name)
        digest.update(path.stat().st_size.to_bytes(8, "big"))
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    return digest.hexdigest()
