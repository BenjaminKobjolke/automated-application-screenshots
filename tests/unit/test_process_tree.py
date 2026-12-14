"""Typed process observations must preserve uncertainty and PID reuse."""

from __future__ import annotations

import psutil

from screenshot_tool import process_tree
from screenshot_tool.process_tree import ProcessIdentity, ProcessObservationKind


class _Process:
    def __init__(
        self,
        *,
        create_time: float = 10.0,
        command: list[str] | None = None,
        running: bool = True,
    ):
        self._create_time = create_time
        self._command = command or ["python", "-m", "owned-process"]
        self._running = running
        self.killed = False

    def create_time(self) -> float:
        return self._create_time

    def cmdline(self) -> list[str]:
        return self._command

    def children(self, recursive: bool = False) -> list[_Process]:
        del recursive
        return []

    def is_running(self) -> bool:
        return self._running

    def kill(self) -> None:
        self.killed = True


def test_kill_uses_retained_handle_and_rechecks_its_identity(monkeypatch):
    retained = _Process()
    times = iter([10.0, 11.0])
    retained.create_time = lambda: next(times)
    monkeypatch.setattr(process_tree.psutil, "Process", lambda _pid: retained)
    monkeypatch.setattr(process_tree.psutil, "wait_procs", lambda processes, **_kwargs: (processes, []))

    process_tree.kill_process_tree(42)

    assert not retained.killed


def test_kill_checks_descendants_before_signalling(monkeypatch):
    child = _Process(create_time=11.0, running=False)
    root = _Process()
    root.children = lambda **_kwargs: [child]
    monkeypatch.setattr(process_tree.psutil, "Process", lambda _pid: root)
    monkeypatch.setattr(process_tree.psutil, "wait_procs", lambda processes, **_kwargs: (processes, []))

    process_tree.kill_process_tree(42)

    assert root.killed
    assert not child.killed


def test_partial_child_inventory_refuses_to_kill_tree(monkeypatch):
    root = _Process()

    def unreadable_children(recursive: bool = False) -> list[_Process]:
        del recursive
        raise psutil.AccessDenied(42)

    root.children = unreadable_children
    monkeypatch.setattr(process_tree.psutil, "Process", lambda _pid: root)

    try:
        process_tree.kill_process_tree(42)
    except psutil.AccessDenied:
        pass
    else:
        raise AssertionError("partial process inventory must preserve the cleanup claim")

    assert not root.killed


def test_observation_returns_matching_process_object(monkeypatch):
    process = _Process()
    monkeypatch.setattr(process_tree.psutil, "Process", lambda _pid: process)
    identity = ProcessIdentity(42, 10.0, "owned-process")

    observation = process_tree.observe_process(identity)

    assert observation.kind is ProcessObservationKind.MATCHING
    assert observation.process is process


def test_observation_distinguishes_absent_and_reused_pid(monkeypatch):
    identity = ProcessIdentity(42, 10.0, "owned-process")
    monkeypatch.setattr(
        process_tree.psutil,
        "Process",
        lambda _pid: (_ for _ in ()).throw(psutil.NoSuchProcess(_pid)),
    )
    assert process_tree.observe_process(identity).kind is ProcessObservationKind.ABSENT

    monkeypatch.setattr(process_tree.psutil, "Process", lambda _pid: _Process(create_time=11.0))
    assert process_tree.observe_process(identity).kind is ProcessObservationKind.REUSED


def test_marker_mismatch_and_unreadable_process_preserve_uncertainty(monkeypatch):
    identity = ProcessIdentity(42, 10.0, "owned-process")
    monkeypatch.setattr(
        process_tree.psutil,
        "Process",
        lambda _pid: _Process(command=["python", "other-process"]),
    )
    assert process_tree.observe_process(identity).kind is ProcessObservationKind.UNREADABLE

    monkeypatch.setattr(
        process_tree.psutil,
        "Process",
        lambda _pid: (_ for _ in ()).throw(psutil.AccessDenied(_pid)),
    )
    assert process_tree.observe_process(identity).kind is ProcessObservationKind.UNREADABLE


def test_marker_read_access_denied_is_unreadable(monkeypatch):
    class _UnreadableCommand(_Process):
        def cmdline(self) -> list[str]:
            raise psutil.AccessDenied(42)

    monkeypatch.setattr(process_tree.psutil, "Process", lambda _pid: _UnreadableCommand())
    identity = ProcessIdentity(42, 10.0, "owned-process")

    assert process_tree.observe_process(identity).kind is ProcessObservationKind.UNREADABLE


def test_zombie_process_is_not_treated_as_definitely_absent(monkeypatch):
    monkeypatch.setattr(
        process_tree.psutil,
        "Process",
        lambda _pid: (_ for _ in ()).throw(psutil.ZombieProcess(_pid)),
    )
    identity = ProcessIdentity(42, 10.0, "owned-process")

    assert process_tree.observe_process(identity).kind is ProcessObservationKind.UNREADABLE
