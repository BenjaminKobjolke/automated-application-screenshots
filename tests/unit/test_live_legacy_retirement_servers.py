"""Tests for the process scan that finds servers still serving a legacy folder."""

from __future__ import annotations

import psutil
import pytest
from legacy_retirement_helpers import FakeProcess, list_processes, server

from screenshot_tool import live_legacy_retirement_servers as servers_module
from screenshot_tool.live_legacy_retirement_servers import folder_server_processes
from screenshot_tool.live_types import LiveError
from screenshot_tool.process_tree import ProcessIdentity


def test_server_scan_finds_only_servers_of_the_folder(tmp_path, monkeypatch) -> None:
    folder = tmp_path / "legacy"
    list_processes(
        monkeypatch,
        server(11, folder),
        server(12, tmp_path / "other"),
        FakeProcess(13, None),  # unreadable: cannot be attributed, skipped
        server(14, tmp_path / "other" / ".." / "legacy", 2.0),
    )
    assert folder_server_processes(folder) == [
        ProcessIdentity(11, 1.0, "--serve"), ProcessIdentity(14, 2.0, "--serve"),
    ]


def test_server_scan_reads_start_times_only_for_matching_servers(tmp_path, monkeypatch) -> None:
    folder = tmp_path / "legacy"
    match = server(11, folder)
    excluded = [
        FakeProcess(12, ["notepad.exe", str(folder)]),
        FakeProcess(13, None),
        FakeProcess(14, []),
        server(15, tmp_path / "other"),
        FakeProcess(16, ["python", "-m", "screenshot_tool.live_detached", "--serve"]),
    ]
    requested = list_processes(monkeypatch, *excluded, match)
    assert folder_server_processes(folder) == [ProcessIdentity(11, 1.0, "--serve")]
    assert "create_time" not in requested
    assert match.start_time_reads == 1
    assert [process.start_time_reads for process in excluded] == [0] * len(excluded)


def test_server_scan_skips_a_server_that_exited_during_the_scan(tmp_path, monkeypatch) -> None:
    list_processes(monkeypatch, server(11, tmp_path, psutil.NoSuchProcess(11)), server(12, tmp_path))
    assert folder_server_processes(tmp_path) == [ProcessIdentity(12, 1.0, "--serve")]


@pytest.mark.parametrize("created", [psutil.AccessDenied(12), psutil.ZombieProcess(12), None])
def test_server_scan_refuses_a_matching_server_without_a_start_time(tmp_path, monkeypatch, created) -> None:
    list_processes(monkeypatch, server(11, tmp_path), server(12, tmp_path, created))
    with pytest.raises(LiveError, match="inventory is incomplete"):
        folder_server_processes(tmp_path)


def test_server_scan_fails_closed_when_inventory_is_unreadable(tmp_path, monkeypatch) -> None:
    def denied(_attrs):
        raise psutil.AccessDenied(0)

    monkeypatch.setattr(servers_module.psutil, "process_iter", denied)
    with pytest.raises(LiveError, match="inventory is incomplete"):
        folder_server_processes(tmp_path)


def test_server_scan_fails_closed_when_the_listing_breaks_off(tmp_path, monkeypatch) -> None:
    def interrupted(_attrs):
        yield server(11, tmp_path)
        raise psutil.AccessDenied(0)

    monkeypatch.setattr(servers_module.psutil, "process_iter", interrupted)
    with pytest.raises(LiveError, match="inventory is incomplete"):
        folder_server_processes(tmp_path)
