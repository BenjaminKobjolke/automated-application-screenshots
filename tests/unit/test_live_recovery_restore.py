"""Allowlisted restoration operations for an owned recovery device."""

from __future__ import annotations

import pytest
from recovery_restore_fakes import (
    AdbRunner,
    StatefulRestoreRunner,
    adb_response,
    restore_executor,
    restore_request,
)

from screenshot_tool import live_recovery_restore
from screenshot_tool.live_recovery_types import ObligationStatus, RestorationProgress
from screenshot_tool.live_types import LiveError


def test_executor_restores_only_requested_obligations_and_persists_each_confirmation():
    runner = StatefulRestoreRunner()
    saved: list[RestorationProgress] = []
    request = restore_request()

    result = restore_executor(runner, request, persist=lambda value: saved.append(value) or True).execute()

    assert result == RestorationProgress(
        uninstall_package=ObligationStatus.DONE,
        rotation=ObligationStatus.DONE,
        network_enabled=ObligationStatus.DONE,
    )
    assert [
        (
            item.uninstall_package,
            item.rotation,
            item.network_enabled,
        )
        for item in saved
    ] == [
        (ObligationStatus.DONE, ObligationStatus.PENDING, ObligationStatus.PENDING),
        (ObligationStatus.DONE, ObligationStatus.DONE, ObligationStatus.PENDING),
        (ObligationStatus.DONE, ObligationStatus.DONE, ObligationStatus.DONE),
    ]
    commands = [args[3:] for args, _ in runner.calls]
    assert ["shell", "pm", "uninstall", "com.example.validation"] in commands
    assert ["shell", "settings", "put", "system", "accelerometer_rotation", "1"] in commands
    assert ["shell", "settings", "put", "system", "user_rotation", "2"] in commands
    assert ["shell", "cmd", "connectivity", "airplane-mode", "disable"] in commands
    assert commands[-1] == ["shell", "sync"]
    assert all("shell" not in args or isinstance(args, list) for args, _ in runner.calls)


def test_null_rotation_values_delete_and_verify_settings_are_absent():
    def respond(argv: list[str]) -> tuple[int, str]:
        command = argv[3:]
        if command[:3] == ["shell", "settings", "get"]:
            return 0, "null\n"
        if command[:3] == ["shell", "settings", "delete"]:
            return 0, ""
        if command == ["shell", "sync"]:
            return 0, ""
        raise AssertionError(f"unexpected adb argv: {argv}")

    runner = AdbRunner(respond)
    request = restore_request(package=None, rotation={"accelerometer_rotation": "null", "user_rotation": "null"}, network=None)

    result = restore_executor(runner, request).execute()

    assert result.rotation is ObligationStatus.DONE
    commands = [args[3:] for args, _ in runner.calls]
    assert ["shell", "settings", "delete", "system", "accelerometer_rotation"] in commands
    assert ["shell", "settings", "delete", "system", "user_rotation"] in commands
    assert commands.count(["shell", "settings", "get", "system", "accelerometer_rotation"]) == 2
    assert commands.count(["shell", "settings", "get", "system", "user_rotation"]) == 2
    assert len(commands) == 7


def test_already_uninstalled_package_is_confirmed_by_successful_package_query():
    runner = AdbRunner(lambda argv: adb_response(argv, installed=False))
    request = restore_request(package="com.example.validation", rotation=None, network=None)

    result = restore_executor(runner, request).execute()

    assert result.uninstall_package is ObligationStatus.DONE
    assert not any(args[3:5] == ["shell", "pm"] for args, _ in runner.calls)
    assert sum(args[3:6] == ["shell", "cmd", "package"] for args, _ in runner.calls) == 1


def test_failed_package_query_does_not_count_as_uninstalled():
    runner = AdbRunner(lambda _argv: (1, "not readable"))
    request = restore_request(package="com.example.validation", rotation=None, network=None)
    saved: list[RestorationProgress] = []

    with pytest.raises(LiveError, match="recovery restoration failed"):
        restore_executor(runner, request, persist=lambda value: saved.append(value) or True).execute()

    assert not saved
    assert not any(args[3:5] == ["shell", "pm"] for args, _ in runner.calls)


def test_persistence_failure_stops_before_the_next_obligation_and_flush():
    runner = AdbRunner(adb_response)
    request = restore_request()

    with pytest.raises(LiveError, match="recovery restoration failed"):
        restore_executor(runner, request, persist=lambda _value: False).execute()

    commands = [args[3:] for args, _ in runner.calls]
    assert ["shell", "pm", "uninstall", "com.example.validation"] in commands
    assert not any(command[:3] == ["shell", "settings", "put"] for command in commands)
    assert commands[-1] != ["shell", "sync"]


def test_done_obligations_are_rechecked_and_reapplied_before_flush():
    runner = StatefulRestoreRunner()
    runner.settings["airplane_mode_on"] = "1"
    request = restore_request(package=None, rotation=None, network=True)
    progress = RestorationProgress(
        uninstall_package=ObligationStatus.NOT_REQUESTED,
        rotation=ObligationStatus.NOT_REQUESTED,
        network_enabled=ObligationStatus.DONE,
    )

    result = restore_executor(runner, request, progress=progress).execute()

    assert result.network_enabled is ObligationStatus.DONE
    commands = [args[3:] for args, _ in runner.calls]
    assert commands.count(["shell", "cmd", "connectivity", "airplane-mode", "disable"]) == 1
    assert commands[-1] == ["shell", "sync"]


def test_network_disabled_restoration_enables_airplane_mode_and_verifies_it():
    runner = StatefulRestoreRunner()
    runner.settings["airplane_mode_on"] = "0"
    request = restore_request(
        package=None,
        rotation={"accelerometer_rotation": "0", "user_rotation": "0"},
        network=False,
    )

    result = restore_executor(runner, request).execute()

    assert result.network_enabled is ObligationStatus.DONE
    commands = [args[3:] for args, _ in runner.calls]
    assert ["shell", "cmd", "connectivity", "airplane-mode", "enable"] in commands
    assert commands.count(["shell", "settings", "get", "global", "airplane_mode_on"]) == 2


def test_unconfirmed_network_readback_keeps_obligation_pending():
    def respond(argv: list[str]) -> tuple[int, str]:
        command = argv[3:]
        if command[:4] == ["shell", "settings", "get", "system"]:
            return 0, "0\n"
        if command == ["shell", "settings", "get", "global", "airplane_mode_on"]:
            return 0, "0\n"
        if command[:4] == ["shell", "cmd", "connectivity", "airplane-mode"]:
            return 0, ""
        raise AssertionError(f"unexpected adb argv: {argv}")

    runner = AdbRunner(respond)
    request = restore_request(
        package=None,
        rotation={"accelerometer_rotation": "0", "user_rotation": "0"},
        network=False,
    )
    saved: list[RestorationProgress] = []

    with pytest.raises(LiveError, match="recovery restoration failed"):
        restore_executor(runner, request, persist=lambda value: saved.append(value) or True).execute()

    assert len(saved) == 1
    assert saved[0].rotation is ObligationStatus.DONE
    assert saved[0].network_enabled is ObligationStatus.PENDING
    assert ["shell", "cmd", "connectivity", "airplane-mode", "enable"] in [
        args[3:] for args, _ in runner.calls
    ]


def test_all_adb_calls_are_bounded_and_target_the_recovered_serial():
    runner = AdbRunner(adb_response)
    request = restore_request(package=None, rotation=None, network=None)

    restore_executor(runner, request).execute()

    assert runner.calls
    for args, kwargs in runner.calls:
        assert args[:3] == ["adb", "-s", "emulator-5554"]
        assert kwargs["timeout"] > 0
        assert kwargs["timeout"] <= live_recovery_restore.RECOVERY_ADB_CALL_SECONDS
        assert kwargs["capture_output"] is True
        assert kwargs["text"] is True
