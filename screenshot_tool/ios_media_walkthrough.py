"""Record one locale and slot of a store-media profile as a walkthrough video.

The app is installed fresh on the slot's dedicated simulator and launched in the locale,
like a still capture. Recording starts on the first scene; each scene is then shown (its
expected text checked) and held for ``dwell`` seconds. Outputs go to
``<out>/videos/<id>/<locale>/<slot>/``: ``raw.mov`` (unchanged simctl output),
``preview.mp4``, web variants and ``video.json`` (facts and hashes, no machine paths).
Nothing is uploaded; a video is a local candidate for review.
"""

from __future__ import annotations

import json
from datetime import date
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .app_logger import AppLogger
from .demo_server import DemoServer
from .ios_app_bundle import AppBundleError, read_app_bundle
from .ios_app_session import AppLaunch, IosAppSession, SceneRequest
from .ios_media_ownership import check_bundle_id
from .ios_media_slot import media_simulator
from .ios_media_profile import MediaLocale, MediaProfile
from .ios_media_resume import profile_sha256
from .ios_media_run import file_sha256, new_run_id, utc_now
from .ios_media_video import (
    SimulatorRecording,
    VideoError,
    normalize_preview,
    probe,
    web_variants,
)
from .ios_simulator import SimulatorInventory
from .ios_simulator_device import SimulatorDeviceControl
from .ios_media_capture import TOOL_DIRECTORY
from .ios_media_device import display_facts
from .ios_media_environment import run_environment
from .live_types import LiveError

VIDEO_SCHEMA = 1

RecordingFactory = Callable[[str, Path], SimulatorRecording]


@dataclass(frozen=True)
class WalkthroughResult:
    """Where the video and its receipt were written."""

    folder: Path
    receipt: Path


class Walkthrough:
    """Records walkthrough videos for a profile; collaborators are injected for tests."""

    def __init__(
        self,
        profile: MediaProfile,
        inventory: SimulatorInventory,
        server_factory: Callable[[int], DemoServer] = lambda port: DemoServer(port=port),
        recording_factory: RecordingFactory = SimulatorRecording,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._profile = profile
        self._inventory = inventory
        self._server_factory = server_factory
        self._recording_factory = recording_factory
        self._sleep = sleep

    def record(
        self, output_root: Path, slot: str, store_locale: str, dwell: float
    ) -> WalkthroughResult:
        """Record every scene of the profile for one slot and locale."""
        device = self._profile.device(slot)
        locale = _locale(self._profile, store_locale)
        if dwell <= 0:
            raise LiveError("dwell must be a positive number of seconds")
        if shutil.which("ffprobe") is None:
            raise VideoError("ffprobe is not on PATH; install ffmpeg before recording")
        try:
            app_build = read_app_bundle(self._profile.app_bundle).identity
        except AppBundleError as error:
            raise LiveError(f"app bundle: {error}; build the app first") from error
        check_bundle_id(self._profile)
        run_id = new_run_id()
        folder = output_root / "videos" / run_id / store_locale / slot
        try:
            server = self._server_factory(self._profile.port)
        except OSError as error:
            raise LiveError(f"port {self._profile.port} is not free: {error}") from error
        try:
            self._day = date.today()  # one date: shown in the status bar and recorded
            with media_simulator(
                self._profile,
                self._inventory,
                device,
                f"walkthrough {run_id}",
                today=lambda: self._day,
            ) as simulator:
                folder.mkdir(parents=True, exist_ok=False)
                simulator.display.use_locale(locale)
                control = simulator.control
                facts = simulator.facts
                wall, shown = self._record_scenes(
                    control, server, locale, folder / "raw.mov", dwell
                )
        finally:
            server.close()
        receipt = self._process(folder, facts, locale, slot, wall, shown, app_build)
        return WalkthroughResult(folder, receipt)

    def _record_scenes(
        self,
        control: SimulatorDeviceControl,
        server: DemoServer,
        locale: MediaLocale,
        raw: Path,
        dwell: float,
    ) -> tuple[float, list[str]]:
        session = IosAppSession(control, server)
        recording = self._recording_factory(control.udid, raw)
        shown: list[str] = []
        try:
            session.start(
                AppLaunch(
                    self._profile.app_bundle,
                    self._profile.bundle_id,
                    locale.launch_args,
                    self._profile.app_settings,
                    self._profile.connect_timeout,
                )
            )
            requests = [
                SceneRequest(s.name, s.screen, s.expected_text[locale.store_locale], s.section)
                for s in self._profile.scenes
            ]
            session.show(requests[0])  # the video opens on a settled first scene
            recording.start()
            for request in requests:
                session.show(request)
                shown.append(request.scene)
                AppLogger.info(f"recording {locale.store_locale}: {request.scene}")
                self._sleep(dwell)
            return recording.stop(), shown
        finally:
            recording.abort()
            session.stop()

    def _process(
        self,
        folder: Path,
        facts: dict[str, str],
        locale: MediaLocale,
        slot: str,
        wall: float,
        shown: list[str],
        app_build: str,
    ) -> Path:
        raw = folder / "raw.mov"
        preview = folder / "preview.mp4"
        raw_facts = probe(raw)
        preview_facts = normalize_preview(raw, wall, preview)
        variants = web_variants(preview, preview_facts, folder)
        files = {"raw": raw, "preview": preview, **{n: folder / f"{n}.mp4" for n in variants}}
        receipt = {
            "schema": VIDEO_SCHEMA,
            "locale": locale.store_locale,
            "slot": slot,
            "version": self._profile.version,
            "profile_sha256": profile_sha256(self._profile),
            "app_build": app_build,
            "simulator": {key: value for key, value in facts.items() if key != "udid"},
            "environment": run_environment(
                self._profile.source,
                TOOL_DIRECTORY,
                self._profile.fixture_revision,
                self._profile.app_settings,
                display_facts(self._profile, self._day),
            ),
            "scenes": shown,
            "wall_seconds": wall,
            "recorded_at": utc_now(),
            "files": {
                name: {
                    "file": path.name,
                    "sha256": file_sha256(path),
                    "bytes": path.stat().st_size,
                    "facts": (
                        raw_facts
                        if name == "raw"
                        else preview_facts
                        if name == "preview"
                        else variants[name]
                    ).as_dict(),
                }
                for name, path in files.items()
            },
            "owner_approval": "not recorded by the tool",
        }
        target = folder / "video.json"
        target.write_text(
            json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return target


def _locale(profile: MediaProfile, store_locale: str) -> MediaLocale:
    for locale in profile.locales:
        if locale.store_locale == store_locale:
            return locale
    raise LiveError(f"locale {store_locale} is not in the profile")
