"""Capture every scene of a store-media profile on its dedicated simulators.

One app install per device and locale (fresh data container, system language set by
launch arguments), one native capture per scene, a receipt after every scene. A scene
that fails ends its locale on that device (the app state is no longer known); other
locales and devices still run, and the run is incomplete until a resume fills the gap.
Simulator state the batch changed (appearance, status bar, boot) is restored at the end.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .app_logger import AppLogger
from .demo_server import DemoServer
from .ios_app_session import AppLaunch, IosAppSession, SceneCapture, SceneRequest
from .ios_media_profile import MediaDevice, MediaLocale, MediaProfile
from .ios_media_run import (
    RunRecord,
    ShotReceipt,
    capture_path,
    file_sha256,
    load_run,
    new_run_id,
    run_dir,
    save_run,
    utc_now,
)
from .ios_media_slots import size_fits
from .ios_simulator import SimulatorError, SimulatorInventory
from .ios_simulator_device import SimulatorDeviceControl
from .live_types import LiveError

_BOOT_TIMEOUT_S = 600.0


@dataclass(frozen=True)
class CaptureResult:
    """Where a batch wrote its captures and what it recorded."""

    run_directory: Path
    record: RunRecord

    @property
    def complete(self) -> bool:
        """Whether the run has no failures (validation still decides exportability)."""
        return not self.record.failures


def profile_sha256(profile: MediaProfile) -> str:
    """Hash of the profile file, so a resume cannot mix captures of two profiles."""
    return hashlib.sha256(profile.source.read_bytes()).hexdigest()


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
        directory, record = self._open_run(output_root, resume_run_id)
        server = self._server_factory(self._profile.port)
        try:
            for device in self._profile.devices:
                if not slots or device.slot in slots:
                    self._capture_device(directory, record, server, device, locales)
        finally:
            server.close()
            record.finished_at = utc_now()
            save_run(directory, record)
        return CaptureResult(directory, record)

    def _open_run(self, output_root: Path, resume_run_id: str | None) -> tuple[Path, RunRecord]:
        digest = profile_sha256(self._profile)
        if resume_run_id is None:
            run_id = new_run_id()
            directory = run_dir(output_root, run_id)
            directory.mkdir(parents=True, exist_ok=False)
            record = RunRecord(run_id, digest, self._profile.version, utc_now())
        else:
            directory = run_dir(output_root, resume_run_id)
            record = load_run(directory)
            if record.profile_sha256 != digest:
                raise LiveError("the profile changed since this run started; start a new run")
            record.failures = []
            record.finished_at = None
        save_run(directory, record)
        return directory, record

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
            control = SimulatorDeviceControl(
                self._inventory.resolve(device.simulator), self._inventory.run
            )
            booted_here = control.boot(_BOOT_TIMEOUT_S)
        except SimulatorError as error:
            record.failures.append(f"{device.slot}: {error}")
            save_run(directory, record)
            return
        previous_appearance = control.appearance()
        try:
            control.set_appearance(self._profile.appearance)
            control.override_status_bar(self._profile.status_bar_time)
            for locale in wanted:
                self._capture_locale(directory, record, server, control, device, locale)
        finally:
            _restore(control, previous_appearance, booted_here)

    def _pending(
        self, directory: Path, record: RunRecord, locale: MediaLocale, device: MediaDevice
    ) -> list[str]:
        """Scenes of one locale and slot without an intact receipt."""
        pending = []
        for scene in self._profile.scenes:
            receipt = record.receipt(locale.store_locale, device.slot, scene.name)
            path = capture_path(directory, locale.store_locale, device.slot, scene.name)
            if receipt is None or not path.is_file() or file_sha256(path) != receipt.sha256:
                pending.append(scene.name)
        return pending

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
        except (LiveError, SimulatorError) as error:
            record.failures.append(f"{where}/{scene_name}: {error}")
            save_run(directory, record)
            AppLogger.error(f"{where}/{scene_name} failed: {error}")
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
            matched_text=capture.matched_text,
            simulator=control.device.name,
            runtime=control.device.runtime_version,
            captured_at=utc_now(),
        )


def _restore(control: SimulatorDeviceControl, appearance: str, booted_here: bool) -> None:
    """Undo the batch's simulator changes; each step is attempted even if one fails."""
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
