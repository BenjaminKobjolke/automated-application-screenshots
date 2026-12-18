"""Open a bounded ADB connection to the exact emulator owned by recovery."""

from __future__ import annotations

import contextlib
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import psutil

from screenshot_tool import android_emulator_runtime as emulator_runtime
from screenshot_tool.android_emulator_host import emulator_command
from screenshot_tool.live_recovery_adb import read_avd_name, read_device_inventory
from screenshot_tool.live_recovery_device_identity import (
    RecoveryLaunchHost,
    avd_processes,
    is_emulator_serial,
    port_is_available,
    process_serial,
    refuse_same_avd_devices,
    refuse_same_avd_processes,
    stop_spawned_child,
)
from screenshot_tool.live_recovery_prior import launched_survivors, resolve_prior_recovery
from screenshot_tool.live_recovery_types import (
    RECOVERY_ADB_CALL_SECONDS,
    RECOVERY_ATTEMPT_SECONDS,
    RECOVERY_BOOT_SECONDS,
    RECOVERY_SHUTDOWN_RESERVE_SECONDS,
)
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import (
    ProcessIdentity,
    ProcessObservationKind,
    observe_process,
)

_POLL_SECONDS = 0.25


class RecoveryRunner(Protocol):
    """Subprocess operations needed by recovery device access."""

    def run(self, args: Sequence[str], **kwargs: object) -> subprocess.CompletedProcess[str]: ...

    def Popen(self, args: Sequence[str], **kwargs: object) -> subprocess.Popen[str]: ...


class ResourceRecorder(Protocol):
    """Persist recovery-owned process and serial evidence before device use."""

    def __call__(
        self,
        *,
        recovery_emulator: ProcessIdentity | None = None,
        recovery_serial: str | None = None,
    ) -> bool: ...


class ServerFence(Protocol):
    """Stop and fence the old owned server before any emulator state is changed."""

    def __call__(self) -> None: ...


@dataclass(frozen=True)
class RecoveredDevice:
    """ADB target tied to the recovered process identity and serial."""

    serial: str
    emulator: ProcessIdentity
    launched: bool


class RecoveryDevice:
    """Reuse a proven owned emulator or cold boot its reserved AVD once."""

    def __init__(
        self,
        *,
        runner: RecoveryRunner,
        adb: str,
        emulator: str,
        avd: str,
        original_emulator: ProcessIdentity | None,
        original_serial: str | None,
        prior_recovery_emulator: ProcessIdentity | None = None,
        prior_recovery_serial: str | None = None,
        persist_resources: ResourceRecorder,
        fence_server: ServerFence,
        total_budget: float = RECOVERY_ATTEMPT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        process_scan: Callable[[str], Sequence[ProcessIdentity]] | None = None,
        port_available: Callable[[int], bool] | None = None,
    ) -> None:
        self._runner = runner
        self._adb = adb
        self._emulator = emulator
        self._avd = avd
        self._original_emulator = original_emulator
        self._original_serial = original_serial
        self._prior_recovery_emulator = prior_recovery_emulator
        self._prior_recovery_serial = prior_recovery_serial
        self._persist_resources = persist_resources
        self._fence_server = fence_server
        self._clock = clock
        self._sleep = sleep
        self._process_scan = process_scan or avd_processes
        self._port_available = port_available or port_is_available
        started = clock()
        attempt_budget = max(0.0, total_budget - RECOVERY_SHUTDOWN_RESERVE_SECONDS)
        self._deadline = started + attempt_budget
        self._boot_deadline = started + min(RECOVERY_BOOT_SECONDS, attempt_budget)
        self._launched_process: subprocess.Popen[str] | None = None

    def open(self, *, boot_if_missing: bool = True) -> RecoveredDevice | None:
        """Fence the prior server and reuse the exact AVD, optionally without booting."""
        self._fence_server()
        inventory = self._device_inventory()
        self._prior_recovery_emulator, self._prior_recovery_serial = resolve_prior_recovery(
            self._prior_recovery_emulator,
            self._prior_recovery_serial,
            self._avd,
            self._process_scan,
            self._persist_resources,
        )
        for identity, serial in (
            (self._prior_recovery_emulator, self._prior_recovery_serial),
            (self._original_emulator, self._original_serial),
        ):
            reused = self._reuse_recorded(inventory, identity, serial)
            if reused is not None:
                return reused
        self._require_recorded_resources_gone(inventory)
        refuse_same_avd_devices(inventory, self._avd, self._read_avd_name)
        refuse_same_avd_processes(self._avd, self._process_scan)
        if not boot_if_missing:
            return None
        return self._cold_boot(inventory)

    def _reuse_recorded(
        self,
        inventory: dict[str, str],
        identity: ProcessIdentity | None,
        serial: str | None,
    ) -> RecoveredDevice | None:
        if identity is None and serial is None:
            return None
        if identity is None or serial is None:
            raise LiveError("owned recovery process identity is unreadable")
        observation = observe_process(identity)
        if observation.kind is ProcessObservationKind.UNREADABLE:
            raise LiveError("owned recovery process identity is unreadable")
        if observation.kind in {ProcessObservationKind.ABSENT, ProcessObservationKind.REUSED}:
            return None
        if observation.process is None or process_serial(observation.process, self._avd) != serial:
            raise LiveError("owned recovery process identity is unreadable")
        state = inventory.get(serial)
        if state is None:
            raise LiveError("owned recovery device is absent while its process is alive")
        if state != "device":
            raise LiveError("owned recovery device is offline")
        if self._read_avd_name(serial) != self._avd:
            raise LiveError("owned recovery AVD identity is unconfirmed")
        self._wait_boot(serial)
        return RecoveredDevice(serial, identity, launched=False)

    def _require_recorded_resources_gone(self, inventory: dict[str, str]) -> None:
        for identity, serial in (
            (self._prior_recovery_emulator, self._prior_recovery_serial),
            (self._original_emulator, self._original_serial),
        ):
            if identity is not None:
                observation = observe_process(identity)
                if observation.kind is ProcessObservationKind.UNREADABLE:
                    raise LiveError("owned recovery process identity is unreadable")
                if observation.kind is ProcessObservationKind.MATCHING:
                    raise LiveError("owned recovery process could not be safely reused")
            if serial is not None and serial in inventory:
                state = inventory[serial]
                if state != "device":
                    raise LiveError("owned recovery device is offline")
                raise LiveError("owned recovery serial is occupied without its recorded process")

    def _cold_boot(self, initial_inventory: dict[str, str]) -> RecoveredDevice:
        port = self._select_port(initial_inventory)
        command = emulator_command(
            RecoveryLaunchHost(self._emulator),
            self._avd,
            headless=True,
            gpu=None,
            no_snapshot_load=True,
        )
        command[3:3] = ["-port", str(port)]
        self._launched_process = self._runner.Popen(
            command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        identity: ProcessIdentity | None = None
        try:
            identity = ProcessIdentity.capture(self._launched_process.pid, self._avd)
            observation = observe_process(identity)
            launched_on_port = (
                observation.kind is ProcessObservationKind.MATCHING
                and observation.process is not None
                and process_serial(observation.process, self._avd) == f"emulator-{port}"
            )
            if not launched_on_port:
                raise LiveError("recovery emulator process identity is unconfirmed")
            if not self._persist_resources(recovery_emulator=identity):
                raise LiveError("recovery process identity could not be persisted")
            serial = f"emulator-{port}"
            self._wait_for_bound_serial(serial)
            if self._read_avd_name(serial) != self._avd:
                raise LiveError("recovery AVD identity is unconfirmed")
            if not self._persist_resources(
                recovery_emulator=identity, recovery_serial=serial
            ):
                raise LiveError("recovery serial identity could not be persisted")
            self._wait_boot(serial)
            self._launched_process = None
            return RecoveredDevice(serial, identity, launched=True)
        except Exception:
            survivors: list[psutil.Process] = []
            if identity is not None:
                with contextlib.suppress(LiveError):
                    survivors = [process for _child, process in launched_survivors(identity, self._avd, self._process_scan)]
            stop_spawned_child(self._launched_process, survivors=survivors)
            self._launched_process = None
            raise

    def _select_port(self, inventory: dict[str, str]) -> int:
        occupied = {
            int(serial.removeprefix("emulator-"))
            for serial in inventory
            if is_emulator_serial(serial)
        }
        for port in range(5554, 5683, 2):
            if port not in occupied and self._port_available(port):
                return port
        raise LiveError("no safe emulator console port is available")

    def _wait_for_bound_serial(self, serial: str) -> None:
        while self._remaining() > 0:
            if self._launched_process is None or self._launched_process.poll() is not None:
                raise LiveError("recovery emulator exited before connecting")
            inventory = self._device_inventory(max_wait=self._remaining_boot())
            if serial in inventory:
                if inventory[serial] != "device":
                    self._sleep(min(_POLL_SECONDS, self._remaining_boot()))
                    continue
                return
            self._sleep(min(_POLL_SECONDS, self._remaining_boot()))
        raise LiveError("recovery emulator boot timed out")

    def _wait_boot(self, serial: str) -> None:
        timeout = min(RECOVERY_BOOT_SECONDS, self._remaining_boot())
        if timeout <= 0:
            raise LiveError("recovery emulator boot timed out")
        emulator_runtime.wait_for_boot(self._runner, self._adb, serial, timeout)

    def _device_inventory(self, *, max_wait: float | None = None) -> dict[str, str]:
        remaining = self._remaining()
        if max_wait is not None:
            remaining = min(remaining, max_wait)
        return read_device_inventory(
            self._runner,
            self._adb,
            timeout=min(RECOVERY_ADB_CALL_SECONDS, remaining),
        )

    def _read_avd_name(self, serial: str) -> str:
        return read_avd_name(
            self._runner,
            self._adb,
            serial,
            timeout=min(RECOVERY_ADB_CALL_SECONDS, self._remaining()),
        )

    def _remaining(self) -> float:
        remaining = self._deadline - self._clock()
        if remaining <= 0:
            raise LiveError("recovery device budget exhausted")
        return remaining

    def _remaining_boot(self) -> float:
        remaining = min(self._deadline, self._boot_deadline) - self._clock()
        if remaining <= 0:
            raise LiveError("recovery emulator boot timed out")
        return remaining


