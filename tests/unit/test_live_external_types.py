"""The external attach command validates before reaching Android."""

import pytest

from screenshot_tool.live_external_types import (
    AppProcessIdentity,
    ExternalAttachment,
    ExternalAttachRequest,
    parse_external_attach_request,
)


def test_request_defaults_and_fractional_timeout() -> None:
    data = {"package": "com.example_app.Test", "pid": 42}
    assert parse_external_attach_request(data) == ExternalAttachRequest(
        "com.example_app.Test", 42, 60.0
    )
    assert parse_external_attach_request({**data, "timeout": 0.25}).timeout == 0.25


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("package", None), ("package", 1), ("package", "example"),
        ("package", "com.0app"), ("package", "com.app;id"),
        ("package", "com.app\n"), ("package", " com.app"),
        ("pid", None), ("pid", "1"), ("pid", 1.0), ("pid", True),
        ("pid", 0), ("pid", -1),
        ("timeout", None), ("timeout", True), ("timeout", "60"),
        ("timeout", 0), ("timeout", -1), ("timeout", 61),
        ("timeout", float("inf")), ("timeout", float("nan")), ("timeout", 10**400),
    ],
)
def test_invalid_request(field: str, value: object) -> None:
    data = {"package": "com.example.app", "pid": 42, field: value}
    with pytest.raises(ValueError, match=field):
        parse_external_attach_request(data)


@pytest.mark.parametrize("required", ["package", "pid"])
def test_required_argument(required: str) -> None:
    data = {"package": "com.example.app", "pid": 42}
    del data[required]
    with pytest.raises(ValueError, match=required):
        parse_external_attach_request(data)


@pytest.mark.parametrize("generation", [None, "owned-generation"])
def test_attachment_reply(generation: str | None) -> None:
    app = AppProcessIdentity("com.example.app", 42, 10001, 12345)
    reply = ExternalAttachment("emulator-5554", "Fake_AVD", app, generation).to_json()
    expected = {
        "ok": True, "command": "reattach_external", "result": "attached",
        "relaunched": False, "reset": False,
        "device": {"serial": "emulator-5554", "avd": "Fake_AVD"},
        "app": {"package": "com.example.app", "pid": 42, "uid": 10001, "start_ticks": 12345},
    }
    if generation is not None:
        expected["generation"] = generation
    assert reply == expected
