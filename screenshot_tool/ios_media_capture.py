"""Capture every scene of a store-media profile on its dedicated simulators.

One app install per device and locale (fresh data container, system language set by
launch arguments), one native capture per scene, a receipt after every scene. A scene
that fails ends its locale on that device (the app state is no longer known); other
locales and devices still run, and the run is incomplete until a resume fills the gap.
Simulator state the batch changed (appearance, status bar, boot) is restored at the end.

Every install replaces the app and its data, so only simulators whose name carries the
profile's ``dedicated_simulator_prefix`` are used, and a run keeps one simulator per slot.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .app_logger import AppLogger
from .demo_server import DemoServer
from .ios_app_bundle import AppBundleError, read_app_bundle
from .ios_app_session import AppLaunch, IosAppSession, SceneCapture, SceneRequest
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
from .ios_media_slots import size_fits
from .ios_simulator import SimulatorDevice, SimulatorError, SimulatorInventory
from .ios_simulator_device import SimulatorDeviceControl
from .live_types import LiveError

_BOOT_TIMEOUT_S = 600.0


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

    def __init__(
        self,
        profile: MediaProfile,
        inventory: SimulatorInventory,
        server_factory: Callable[[int], DemoServer] = lambda port: DemoServer(port=port),
    ) -> None:
        self._profile = profile
        self._inventory = inventory
        self._server_factory = server_factory

    def capture(
        self,
        output_root: Path,
        resume_run_id: str | None = None,
        slots: Sequence[str] = (),
        locales: Sequence[str] = (),
    ) -> CaptureResult:
        """Capture into a new run, or fill the missing shots of ``resume_run_id``."""
        check_scope(self._profile, slots, locales)
        try:
            app_build = read_app_bundle(self._profile.app_bundle).identity
        except AppBundleError as error:
            raise LiveError(f"app bundle: {error}; build the app first") from error
        server = self._server_factory(self._profile.port)
        try:
            directory, record = open_run(
                self._profile, output_root, app_build, resume_run_id, (slots, locales)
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
            control = SimulatorDeviceControl(self._dedicated(record, device), self._inventory.run)
            booted_here = control.boot(_BOOT_TIMEOUT_S)
        except (LiveError, SimulatorError) as error:
            self._fail(directory, record, f"{ANY_LOCALE}/{device.slot}", error)
            return
        previous_appearance = ""
        try:
            previous_appearance = control.appearance()
            control.set_appearance(self._profile.appearance)
            control.override_status_bar(self._profile.status_bar_time)
            for locale in wanted:
                self._capture_locale(directory, record, server, control, device, locale)
        except (LiveError, SimulatorError) as error:
            self._fail(directory, record, f"{ANY_LOCALE}/{device.slot}", error)
        finally:
            _restore(control, previous_appearance, booted_here)

    def _dedicated(self, record: RunRecord, device: MediaDevice) -> SimulatorDevice:
        """Resolve the slot's simulator; refuse a shared one or a switch within a run."""
        resolved = self._inventory.resolve(device.simulator)
        prefix = self._profile.dedicated_simulator_prefix
        if not resolved.name.startswith(prefix):
            raise LiveError(
                f"simulator '{resolved.name}' is not dedicated to media (its name must start "
                f"with '{prefix}'); installing would delete that simulator's app data"
            )
        used = record.simulators.setdefault(device.slot, resolved.udid)
        if used != resolved.udid:
            raise LiveError(f"this run used another simulator for {device.slot}; start a new run")
        return resolved

    def _fail(self, directory: Path, record: RunRecord, where: str, error: Exception) -> None:
        record.failures.append(failure(where, error, directory))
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


def _restore(control: SimulatorDeviceControl, appearance: str, booted_here: bool) -> None:
    """Undo the batch's simulator changes; each step is attempted even if one fails."""
    # simctl cannot read overrides back, so the status bar is cleared, not restored; the
    # simulator is dedicated to media, so no one else's overrides are lost.
    steps: list[tuple[str, Callable[[], None]]] = [("status bar", control.clear_status_bar)]
    if appearance in ("light", "dark"):
        steps.append(("appearance", lambda: control.set_appearance(appearance)))
    if booted_here:
        steps.append(("shutdown", control.shutdown))
    for name, step in steps:
        try:
            step()
        except SimulatorError as error:
            AppLogger.warning(f"could not restore simulator {name}: {error}")
