"""The detached server registers its own identity against a still-current launcher claim."""

from __future__ import annotations

import os
from pathlib import Path

import psutil
import pytest

from screenshot_tool import live_owned_stop
from screenshot_tool.live_owned_server import SERVER_MODULE, register_server
from screenshot_tool.live_ownership import OwnedSession
from screenshot_tool.live_reservations import AvdReservation, ReservationState, ReservationStore
from screenshot_tool.process_tree import ProcessIdentity

AVD = "Pixel_9_Demos"
GENERATION = "generation-a"


def claimed(tmp_path: Path, launcher: ProcessIdentity | None) -> tuple[OwnedSession, ReservationStore]:
    folder = tmp_path / "session"
    store = ReservationStore(tmp_path / "reservations")
    assert store.acquire(AVD, "owner-a", GENERATION, folder) is not None
    if launcher is not None:
        assert store.update(AVD, GENERATION, launcher=launcher)
    return OwnedSession("owner-a", GENERATION, AVD, folder), store


def own_identity() -> ProcessIdentity:
    return ProcessIdentity.capture(os.getpid(), SERVER_MODULE)


def parent_identity() -> ProcessIdentity:
    return ProcessIdentity.capture(os.getppid(), SERVER_MODULE)


def refused(record: OwnedSession, store: ReservationStore, match: str) -> None:
    """Registration fails before publication and never records a server."""
    published: list[bool] = []
    before = store.reservation_path(AVD).read_bytes()
    with pytest.raises(RuntimeError, match=match):
        register_server(record, store, lambda: published.append(True))
    assert published == []
    assert store.reservation_path(AVD).read_bytes() == before


@pytest.mark.parametrize("launcher", [own_identity, parent_identity], ids=["same-pid", "split-pid"])
def test_server_registers_itself_then_publishes_under_the_reservation_lock(tmp_path: Path, launcher) -> None:
    record, store = claimed(tmp_path, launcher())
    seen: list[ProcessIdentity | None] = []

    def publish() -> None:
        current = store._read(store.reservation_path(AVD), AVD)
        seen.append(None if current is None else current.server)

    server = register_server(record, store, publish)

    assert server.pid == os.getpid()
    assert seen == [server]  # the server is recorded before its session becomes visible
    held = store.held_avd(AVD)
    assert held is not None
    assert (held.server, held.launcher) == (server, launcher())


def test_legacy_claim_without_launcher_evidence_is_refused(tmp_path: Path) -> None:
    refused(*claimed(tmp_path, None), match="fenced")


def test_foreign_or_unreadable_launcher_is_refused(tmp_path: Path) -> None:
    parent = parent_identity()
    record, store = claimed(tmp_path, ProcessIdentity(parent.pid, parent.create_time - 1, SERVER_MODULE))
    refused(record, store, match="foreign")

    gone = next(pid for pid in range(4_000_000, 4_100_000, 4) if not psutil.pid_exists(pid))
    assert store.update(AVD, GENERATION, launcher=ProcessIdentity(gone, 1.0, SERVER_MODULE))
    refused(record, store, match="unreadable")

    own = own_identity()
    assert store.update(AVD, GENERATION, launcher=ProcessIdentity(own.pid, own.create_time - 1, SERVER_MODULE))
    refused(record, store, match="changed")


@pytest.mark.parametrize("state", [ReservationState.STOPPING, ReservationState.ERROR])
def test_fenced_claim_is_refused(tmp_path: Path, state: ReservationState) -> None:
    record, store = claimed(tmp_path, own_identity())
    assert store.update(AVD, GENERATION, state=state, ready=False)

    refused(record, store, match="fenced")


def test_replaced_generation_or_folder_is_refused(tmp_path: Path) -> None:
    record, store = claimed(tmp_path, own_identity())

    refused(OwnedSession("owner-a", "generation-b", AVD, record.folder), store, match="fenced")
    refused(OwnedSession("owner-a", GENERATION, AVD, tmp_path / "other"), store, match="fenced")
    refused(OwnedSession("owner-b", GENERATION, AVD, record.folder), store, match="fenced")


def test_server_and_launcher_are_each_stopped_once(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[int] = []
    monkeypatch.setattr(
        live_owned_stop, "_stop_recorded_process", lambda identity, _label: stopped.append(identity.pid)
    )
    server = ProcessIdentity(200, 2.0, SERVER_MODULE)
    launcher = ProcessIdentity(100, 1.0, SERVER_MODULE)

    def reservation(launcher_identity: ProcessIdentity | None) -> AvdReservation:
        return AvdReservation("owner-a", GENERATION, AVD, "folder", server=server, launcher=launcher_identity)

    assert live_owned_stop._stop_server_processes(reservation(launcher)) is None
    assert live_owned_stop._stop_server_processes(reservation(ProcessIdentity(200, 2.0, SERVER_MODULE))) is None
    assert live_owned_stop._stop_server_processes(reservation(None)) is None

    assert stopped == [200, 100, 200, 200]


def test_unreadable_launcher_evidence_stops_the_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    failure = live_owned_stop.ShutdownFailure.PROCESS_IDENTITY_UNREADABLE
    monkeypatch.setattr(
        live_owned_stop,
        "_stop_recorded_process",
        lambda identity, _label: failure if identity.pid == 100 else None,
    )
    reservation = AvdReservation(
        "owner-a", GENERATION, AVD, "folder",
        server=ProcessIdentity(200, 2.0, SERVER_MODULE), launcher=ProcessIdentity(100, 1.0, SERVER_MODULE),
    )

    assert live_owned_stop._stop_server_processes(reservation) is failure


def test_a_launcher_kill_failure_uses_the_existing_failure_vocabulary(monkeypatch: pytest.MonkeyPatch) -> None:
    own = own_identity()
    launcher = ProcessIdentity(own.pid, own.create_time, "")

    def denied(_process: object) -> None:
        raise PermissionError("kill denied")

    monkeypatch.setattr(live_owned_stop, "kill_process_tree", denied)
    reservation = AvdReservation("owner-a", GENERATION, AVD, "folder", launcher=launcher)

    assert live_owned_stop._stop_server_processes(reservation) is live_owned_stop.ShutdownFailure.SERVER_KILL_FAILED
