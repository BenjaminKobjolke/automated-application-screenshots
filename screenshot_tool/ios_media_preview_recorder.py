"""Record a profile's scripted interaction and turn it into an App Preview candidate.

Output, under ``<out>/app-previews/<id>/<locale>/<slot>/``:

* ``raw.mov``         the untouched simulator recording;
* ``app-preview.mp4`` the candidate in Apple's format (see ``ios_media_app_preview``);
* ``frame-first|middle|last|poster.png`` for review, the poster being a suggestion;
* ``app-preview.json`` timeline, checks, environment and hashes; Apple's acceptance
  and the owner's approval are recorded as not established.

Nothing is padded: if the real interaction is shorter than 15 s the candidate is
refused (the raw recording stays for inspection) and the script must be lengthened.
"""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .app_logger import AppLogger
from .demo_server import DemoServer
from .ios_app_bundle import AppBundleError, read_app_bundle
from .ios_app_diagnostics import AppDiagnostics
from .ios_app_session import AppLaunch, IosAppSession, SceneRequest
from .ios_media_app_preview import PREVIEW_SIZES, encode_app_preview, extract_frames
from .ios_media_capture import TOOL_DIRECTORY
from .ios_media_device import display_facts
from .ios_media_environment import run_environment
from .ios_media_ownership import check_bundle_id
from .ios_media_profile import MediaLocale, MediaProfile
from .ios_media_resume import profile_sha256
from .ios_media_run import file_sha256, new_run_id, utc_now
from .ios_media_slot import media_simulator
from .ios_media_video import SimulatorRecording, VideoError
from .ios_simulator import SimulatorInventory
from .live_types import LiveError

PREVIEW_SCHEMA = 1


@dataclass(frozen=True)
class PreviewResult:
    """Where the candidate was written and whether it passed the local checks."""

    folder: Path
    receipt: Path
    issues: tuple[str, ...]


class AppPreviewRecorder:
    """Runs the profile's ``app_preview`` script while the simulator records."""

    def __init__(
        self,
        profile: MediaProfile,
        inventory: SimulatorInventory,
        server_factory: Callable[[int], DemoServer] = lambda port: DemoServer(port=port),
        recording_factory: Callable[[str, Path], SimulatorRecording] = SimulatorRecording,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._profile = profile
        self._inventory = inventory
        self._server_factory = server_factory
        self._recording_factory = recording_factory
        self._sleep = sleep

    def record(self, output_root: Path, slot: str, store_locale: str) -> PreviewResult:
        """Record, encode, check and describe one App Preview candidate."""
        profile = self._profile
        if profile.app_preview is None:
            raise LiveError("the profile has no app_preview script")
        if slot not in PREVIEW_SIZES:
            raise LiveError(f"no App Preview size for {slot}")
        if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
            raise VideoError("ffmpeg and ffprobe must be on PATH before recording")
        locale = next((x for x in profile.locales if x.store_locale == store_locale), None)
        if locale is None:
            raise LiveError(f"locale {store_locale} is not in the profile")
        check_bundle_id(profile)
        try:
            app_build = read_app_bundle(profile.app_bundle).identity
        except AppBundleError as error:
            raise LiveError(f"app bundle: {error}; build the app first") from error
        run_id = new_run_id()
        folder = output_root / "app-previews" / run_id / store_locale / slot
        try:
            server = self._server_factory(profile.port)
        except OSError as error:
            raise LiveError(f"port {profile.port} is not free: {error}") from error
        try:
            self._day = date.today()  # one date: shown in the status bar and recorded
            with media_simulator(
                profile,
                self._inventory,
                profile.device(slot),
                f"app preview {run_id}",
                today=lambda: self._day,
            ) as simulator:
                folder.mkdir(parents=True, exist_ok=False)
                simulator.display.use_locale(locale)
                session = IosAppSession(simulator.control, server)
                wall, timeline = self._perform(session, simulator.control, locale, folder)
                facts = simulator.facts
        finally:
            server.close()
        tail = 0.0  # the closing waits: the screen is still, so simctl writes no frames
        for step in reversed(profile.app_preview.steps):
            if step.action != "wait":
                break
            tail += step.seconds
        check = encode_app_preview(
            folder / "raw.mov", wall, slot, folder / "app-preview.mp4", still_tail=tail
        )
        frames = extract_frames(
            folder / "app-preview.mp4", folder, profile.app_preview.poster_seconds
        )
        receipt = folder / "app-preview.json"
        payload = {
            "schema": PREVIEW_SCHEMA,
            "locale": store_locale,
            "slot": slot,
            "version": profile.version,
            "profile_sha256": profile_sha256(profile),
            "app_build": app_build,
            "simulator": {key: value for key, value in facts.items() if key != "udid"},
            "environment": run_environment(
                profile.source,
                TOOL_DIRECTORY,
                profile.fixture_revision,
                profile.app_settings,
                display_facts(profile, self._day),
            ),
            "wall_seconds": wall,
            "timeline": timeline,
            "checks": {"facts": check.facts, "issues": list(check.issues)},
            "frames": frames,
            "poster_seconds": profile.app_preview.poster_seconds,
            "files": {name: file_sha256(folder / name) for name in ("raw.mov", "app-preview.mp4")},
            "recorded_at": utc_now(),
            "apple_acceptance": "unverified (local checks only; nothing uploaded)",
            "owner_approval": "not recorded by the tool",
        }
        receipt.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", "utf-8")
        return PreviewResult(folder, receipt, check.issues)

    def _perform(
        self, session: IosAppSession, control: object, locale: MediaLocale, folder: Path
    ) -> tuple[float, list[dict[str, object]]]:
        profile = self._profile
        script = profile.app_preview
        assert script is not None
        session.start(
            AppLaunch(
                profile.app_bundle,
                profile.bundle_id,
                locale.launch_args,
                profile.app_settings,
                profile.connect_timeout,
            )
        )
        diagnostics = None
        if profile.diagnostics_log is not None:
            diagnostics = AppDiagnostics(session.device, profile.bundle_id, profile.diagnostics_log)
            diagnostics.require_start(profile.fixture_revision)
        recording = self._recording_factory(session.device.udid, folder / "raw.mov")
        timeline: list[dict[str, object]] = []
        try:
            session.show(SceneRequest("start", script.start, ()))
            if diagnostics is not None:
                errors = diagnostics.new_errors()
                if errors:  # an error on the first screen stays visible in the whole recording
                    raise LiveError(
                        f"the app reported errors before recording: {'; '.join(errors[:3])}"
                    )
            recording.start()
            started = time.monotonic()
            for step in script.steps:
                at = round(time.monotonic() - started, 2)
                request = step.request(locale.store_locale)
                if request is None:
                    self._sleep(step.seconds)
                else:
                    expected = step.expect[locale.store_locale] if step.expect else ()
                    session.act(request, expected)
                timeline.append({"at": at, "do": step.action, "text": request and request.text})
                AppLogger.info(f"app preview {locale.store_locale}: {step.action} at {at}s")
            wall = recording.stop()
        finally:
            recording.abort()
            session.stop()
        if diagnostics is not None:
            errors = diagnostics.new_errors()
            if errors:
                raise LiveError(
                    f"the app reported errors during the preview: {'; '.join(errors[:3])}"
                )
        return wall, timeline
