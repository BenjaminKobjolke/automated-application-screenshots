"""Capture every scene of a store-media profile on its dedicated simulators.

One app install per device and locale (fresh data container; the simulator's system
language and region switched to the locale), one native capture per scene, a receipt
after every scene. A scene
that fails ends its locale on that device (the app state is no longer known); other
locales and devices still run, and the run is incomplete until a resume fills the gap.
Simulator state the batch changed (appearance, Dynamic Type, status bar, system locale,
boot) is restored at the end.

Every install replaces the app and its data, so only the profile's dedicated simulators
are used, each locked for the batch (see ``ios_media_ownership``), and a run keeps one
simulator per slot. A run records its environment and refuses to resume under another.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from PIL import Image

from .app_logger import AppLogger
from .demo_server import DemoServer
from .ios_app_bundle import AppBundleError, read_app_bundle
from .ios_app_diagnostics import AppDiagnostics
from .ios_app_session import AppLaunch, IosAppSession, SceneCapture, SceneRequest
from .ios_media_device import display_facts
from .ios_media_environment import check_same, run_environment
from .ios_media_ownership import check_bundle_id
from .ios_media_profile import MediaDevice, MediaLocale, MediaProfile
from .ios_media_resume import (
    ANY_LOCALE,
    check_scope,
    failure,
    missing_shots,
    open_run,
    shot_intact,
)
from .ios_media_run import RunRecord, ShotReceipt, capture_path, file_sha256, save_run, utc_now
from .ios_media_slot import SlotSimulator, media_simulator
from .ios_media_slots import size_fits
from .ios_simulator import SimulatorError, SimulatorInventory
from .ios_simulator_device import SimulatorDeviceControl
from .live_types import LiveError

TOOL_DIRECTORY = Path(__file__).resolve().parent


@dataclass(frozen=True)
class CaptureResult:
    """Where a batch wrote its captures and what it recorded."""

    run_directory: Path
    record: RunRecord
    missing: tuple[str, ...]  # locale/slot/scene of the profile still without a capture

    @property
    def complete(self) -> bool:
        """Every shot of the profile is captured (validation still decides exportability)."""
        return not self.missing and not self.record.failures


class MediaBatch:
    """Runs a profile's captures; collaborators are injected for tests."""

    start_line_timeout = 20.0  # seconds the app has to write its diagnostics start line

    def __init__(
        self,
        profile: MediaProfile,
        inventory: SimulatorInventory,
        server_factory: Callable[[int], DemoServer] = lambda port: DemoServer(port=port),
        today: Callable[[], date] = date.today,
    ) -> None:
        self._profile = profile
        self._inventory = inventory
        self._server_factory = server_factory
        self._today = today
        self._run_day = today

    def capture(
        self,
        output_root: Path,
        resume_run_id: str | None = None,
        slots: Sequence[str] = (),
        locales: Sequence[str] = (),
    ) -> CaptureResult:
        """Capture into a new run, or fill the missing shots of ``resume_run_id``."""
        check_scope(self._profile, slots, locales)
        check_bundle_id(self._profile)
        try:
            app_build = read_app_bundle(self._profile.app_bundle).identity
        except AppBundleError as error:
            raise LiveError(f"app bundle: {error}; build the app first") from error
        # One date for the whole run, even one that crosses midnight: it is recorded.
        day = self._today()
        self._run_day = lambda: day
        environment = run_environment(
            self._profile.source,
            TOOL_DIRECTORY,
            self._profile.fixture_revision,
            self._profile.app_settings,
            display_facts(self._profile, day),
        )
        try:
            # Before anything is installed: a busy port would make every launch fail.
            server = self._server_factory(self._profile.port)
        except OSError as error:
            raise LiveError(f"port {self._profile.port} is not free: {error}") from error
        try:
            directory, record = open_run(
                self._profile, output_root, app_build, resume_run_id, (slots, locales), environment
            )
            try:
                for device in self._profile.devices:
                    if not slots or device.slot in slots:
                        self._capture_device(directory, record, server, device, locales)
            finally:
                record.finished_at = utc_now()
                save_run(directory, record)
        finally:
            server.close()
        missing = missing_shots(self._profile, directory, record)
        return CaptureResult(directory, record, tuple(missing))

    def _capture_device(
        self,
        directory: Path,
        record: RunRecord,
        server: DemoServer,
        device: MediaDevice,
        locales: Sequence[str],
    ) -> None:
        wanted = [
            locale
            for locale in self._profile.locales
            if (not locales or locale.store_locale in locales)
            and self._pending(directory, record, locale, device)
        ]
        if not wanted:
            return
        try:
            with media_simulator(
                self._profile,
                self._inventory,
                device,
                f"store media run {record.run_id}",
                record.simulators.get(device.slot),
                self._run_day,
            ) as simulator:
                self._bind(directory, record, device, simulator)
                for locale in wanted:
                    simulator.display.use_locale(locale)
                    self._capture_locale(
                        directory, record, server, simulator.control, device, locale
                    )
        except (LiveError, SimulatorError) as error:
            self._fail(directory, record, f"{ANY_LOCALE}/{device.slot}", error)

    @staticmethod
    def _bind(
        directory: Path, record: RunRecord, device: MediaDevice, simulator: SlotSimulator
    ) -> None:
        """A run keeps one simulator (UDID, model, runtime build) per slot."""
        recorded = record.devices.setdefault(device.slot, simulator.facts)
        check_same(recorded, simulator.facts, f"the simulator for {device.slot}")
        record.simulators.setdefault(device.slot, simulator.control.udid)
        save_run(directory, record)

    def _fail(self, directory: Path, record: RunRecord, where: str, error: Exception) -> None:
        record.failures.append(failure(where, error, directory, self._profile))
        save_run(directory, record)
        AppLogger.error(record.failures[-1])

    def _pending(
        self, directory: Path, record: RunRecord, locale: MediaLocale, device: MediaDevice
    ) -> list[str]:
        """Scenes of one locale and slot without an intact receipt."""
        return [
            scene.name
            for scene in self._profile.scenes
            if not shot_intact(directory, record, locale.store_locale, device.slot, scene.name)
        ]

    def _capture_locale(
        self,
        directory: Path,
        record: RunRecord,
        server: DemoServer,
        control: SimulatorDeviceControl,
        device: MediaDevice,
        locale: MediaLocale,
    ) -> None:
        pending = set(self._pending(directory, record, locale, device))
        session = IosAppSession(control, server)
        where = f"{locale.store_locale}/{device.slot}"
        scene_name = "app start"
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
            diagnostics = self._diagnostics(control)
            for scene in self._profile.scenes:
                if scene.name not in pending:
                    continue
                scene_name = scene.name
                target = capture_path(directory, locale.store_locale, device.slot, scene.name)
                capture = session.capture(
                    SceneRequest(
                        scene.name,
                        scene.screen,
                        scene.expected_text[locale.store_locale],
                        scene.section,
                    ),
                    target,
                )
                if diagnostics is not None:
                    _reject_on_app_errors(diagnostics, target)
                    record.network_refused[where] = diagnostics.network_refusals()
                record.record(
                    self._receipt(directory, control, device, locale, scene.name, capture)
                )
                save_run(directory, record)
                AppLogger.info(f"captured {where}/{scene.name}")
        except (LiveError, SimulatorError, OSError) as error:
            # OSError: an unreadable app frame or capture file; the shot is retried on resume.
            self._fail(directory, record, f"{where}/{scene_name}", error)
        finally:
            session.stop()

    def _diagnostics(self, control: SimulatorDeviceControl) -> AppDiagnostics | None:
        """The app's log, after checking that the launched app is the expected fixture."""
        if self._profile.diagnostics_log is None:
            return None
        diagnostics = AppDiagnostics(
            control, self._profile.bundle_id, self._profile.diagnostics_log
        )
        diagnostics.require_start(self._profile.fixture_revision, self.start_line_timeout)
        return diagnostics

    def _receipt(
        self,
        directory: Path,
        control: SimulatorDeviceControl,
        device: MediaDevice,
        locale: MediaLocale,
        scene: str,
        capture: SceneCapture,
    ) -> ShotReceipt:
        with Image.open(capture.path) as image:
            size = image.size
        if not size_fits(device.slot, size):
            capture.path.unlink(missing_ok=True)
            raise LiveError(
                f"{device.simulator} captures {size[0]}x{size[1]}, which does not fit "
                f"{device.slot}; choose a simulator with that display"
            )
        return ShotReceipt(
            locale=locale.store_locale,
            slot=device.slot,
            scene=scene,
            file=capture.path.relative_to(directory).as_posix(),
            sha256=file_sha256(capture.path),
            width=size[0],
            height=size[1],
            frame_difference=capture.agreement.mean_difference,
            frame_worst_cell=capture.agreement.worst_cell,
            matched_text=capture.matched_text,
            simulator=control.device.name,
            runtime=control.device.runtime_version,
            captured_at=utc_now(),
        )


def _reject_on_app_errors(diagnostics: AppDiagnostics, target: Path) -> None:
    """A framework error (overflow, error box) may be visible in the frame: drop the shot."""
    errors = diagnostics.new_errors()
    if errors:
        target.unlink(missing_ok=True)
        raise LiveError(f"the app reported errors: {'; '.join(errors[:3])}")
