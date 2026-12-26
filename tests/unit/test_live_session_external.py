"""Verify that attaching to an external process only reads app and device evidence."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call

import pytest
from live_session_helpers import make_session

from screenshot_tool.android_app_process import AndroidAppProcess
from screenshot_tool.emulator_claim import OwnedClaim, RegistryGuard
from screenshot_tool.live_config import LiveTarget
from screenshot_tool.live_external_types import (
    AppProcessIdentity,
    ExternalAttachReason,
    ExternalAttachRefused,
    ExternalAttachRequest,
)
from screenshot_tool.live_session_external import attach_external_app
from screenshot_tool.live_types import LiveConnectionLost, LiveError, LiveEventTimeout

_APP = AppProcessIdentity("com.example.app", 42, 10234, 12345)
_REQUEST = ExternalAttachRequest(_APP.package, _APP.pid, 0.1)
_SERIAL = "emulator-5554"
_AVD = "Fake_AVD"


@pytest.fixture
def attach_host(tmp_path: Path):
    session, emulator = make_session(tmp_path)
    session.settings = replace(session.settings, avd=_AVD)
    session._device = _SERIAL
    session.daemon.is_running.return_value = False
    emulator.serial = _SERIAL
    emulator.claim = Mock(spec=RegistryGuard)
    probe = Mock(spec=AndroidAppProcess)
    probe.avd_name.return_value = _AVD
    probe.identity.return_value = _APP
    probe.has_connection.return_value = True
    emulator.app_process.return_value = probe
    yield session, emulator, probe
    session.daemon.stop.assert_not_called()
    session.daemon.start.assert_not_called()
    session.app_link.accept_and_reset.assert_not_called()
    emulator.reverse_port.assert_not_called()
    emulator.wake_and_dismiss.assert_not_called()
    emulator.ensure.assert_not_called()
    emulator.device_screen.return_value.launch_app.assert_not_called()
    assert all(
        invocation.args[0] == {"command": "list_screens"}
        for invocation in session.app_link.request.call_args_list
    )


@pytest.mark.parametrize("old_connection", ["closed", "wrong_uid", "ready"])
def test_attach_and_repeat(attach_host, old_connection: str) -> None:
    session, emulator, probe = attach_host
    if old_connection == "closed":
        session.app_link.request.side_effect = [LiveConnectionLost("closed"), None, None]
    if old_connection == "wrong_uid":
        probe.has_connection.side_effect = [False, True, True]
    attached = attach_external_app(session, _REQUEST)
    assert attach_external_app(session, _REQUEST) == attached
    assert attached.app == _APP
    assert (attached.serial, attached.avd) == (_SERIAL, _AVD)
    assert session._external
    assert session.app_link.daemon.is_running()
    assert session.app_link.daemon.output == ""
    assert session._system_window.app_package == _APP.package
    assert session._system_window.device_controls() is emulator.device_screen.return_value
    assert session.server.accept.call_count == (0 if old_connection == "ready" else 1)


def test_waits_until_flutter_exits(attach_host) -> None:
    session, _, _ = attach_host
    session.daemon.is_running.side_effect = [True, False]
    request = replace(_REQUEST, timeout=1.0)
    assert attach_external_app(session, request).app == _APP
    assert session.daemon.is_running.call_count == 2


def test_flutter_still_running_leaves_session_alone(attach_host) -> None:
    session, emulator, _ = attach_host
    session._external = False
    session.daemon.is_running.return_value = True
    _refused(session, ExternalAttachReason.FLUTTER_STILL_RUNNING)
    assert not session._external
    session.server.accept.assert_not_called()
    emulator.app_process.assert_not_called()


@pytest.mark.parametrize("case", ["avd", "serial", "target"])
def test_device_mismatch(attach_host, case: str) -> None:
    session, emulator, probe = attach_host
    if case == "avd":
        probe.avd_name.return_value = "Different_AVD"
    elif case == "serial":
        emulator.serial = None
    else:
        session.settings = replace(session.settings, target=LiveTarget.WINDOWS)
    _refused(session, ExternalAttachReason.DEVICE_MISMATCH)
    session.server.accept.assert_not_called()


@pytest.mark.parametrize("case", ["foreign", "fenced", "fenced_during_attach", "owned"])
def test_owned_device_generation(attach_host, case: str) -> None:
    session, emulator, _ = attach_host
    claim = Mock(spec=OwnedClaim, avd=_AVD, generation="generation")
    emulator.claim = claim
    claim.validate_serial.return_value = case != "foreign"
    if case == "fenced":
        claim.validate_serial.side_effect = LiveError("generation fenced")
    if case == "fenced_during_attach":
        claim.validate_serial.side_effect = [True, LiveError("generation fenced")]
    if case == "owned":
        assert attach_external_app(session, _REQUEST).generation == "generation"
    else:
        _refused(session, ExternalAttachReason.DEVICE_MISMATCH)
    assert claim.validate_serial.call_args == call(_SERIAL, _AVD)


@pytest.mark.parametrize("identity", [None, replace(_APP, pid=99)])
def test_process_mismatch(attach_host, identity: AppProcessIdentity | None) -> None:
    session, _, probe = attach_host
    probe.identity.return_value = identity
    _refused(session, ExternalAttachReason.PROCESS_MISMATCH)
    assert session._external
    session.app_link.request.assert_not_called()
    session.server.accept.assert_not_called()


def test_no_matching_app(attach_host) -> None:
    session, _, _ = attach_host
    session.server.accept.return_value = False
    session.app_link.request.side_effect = LiveConnectionLost("no app connection")
    _refused(session, ExternalAttachReason.NO_MATCHING_APP)
    session.server.accept.assert_called_once()


@pytest.mark.parametrize("error", [LiveEventTimeout("silent"), LiveError("app rejected probe")])
def test_nonresponding_app_keeps_its_connection(attach_host, error: LiveError) -> None:
    session, _, _ = attach_host
    session.app_link.request.side_effect = [LiveConnectionLost("closed"), error]
    _refused(session, ExternalAttachReason.APP_NOT_RESPONDING)
    session.server.accept.assert_called_once()
    session.server.close.assert_not_called()


def test_timed_out_probe_send_keeps_its_connection(attach_host) -> None:
    session, _, _ = attach_host
    error = LiveConnectionLost("send expired")
    error.__cause__ = TimeoutError("send expired")
    session.app_link.request.side_effect = error
    _refused(session, ExternalAttachReason.APP_NOT_RESPONDING)
    session.server.accept.assert_not_called()
    session.server.close.assert_not_called()


@pytest.mark.parametrize("identity", [None, replace(_APP, start_ticks=99), replace(_APP, uid=99)])
def test_process_changes_during_probe(attach_host, identity: AppProcessIdentity | None) -> None:
    session, _, probe = attach_host
    probe.identity.side_effect = [_APP, identity]
    _refused(session, ExternalAttachReason.PROCESS_CHANGED)
    session.server.close.assert_not_called()


@pytest.mark.parametrize("read", ["avd_name", "identity", "has_connection"])
def test_unreadable_device(attach_host, read: str) -> None:
    session, _, probe = attach_host
    getattr(probe, read).side_effect = LiveError("adb failed")
    _refused(session, ExternalAttachReason.DEVICE_UNREADABLE)


def _refused(session, reason: ExternalAttachReason) -> None:
    with pytest.raises(ExternalAttachRefused) as refused:
        attach_external_app(session, _REQUEST)
    assert refused.value.reason is reason
