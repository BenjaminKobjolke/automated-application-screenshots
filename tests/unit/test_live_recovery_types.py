"""Strict request and reply contracts for owned live-session recovery."""

import json

import pytest
from pydantic import ValidationError

from screenshot_tool.live_recovery_types import (
    RecoveryAction,
    RecoveryReason,
    RecoveryReply,
    RecoveryRequest,
    RestorationRequest,
    recovery_request_digest,
)


def request_json(**overrides: object) -> str:
    request: dict[str, object] = {
        "schema_version": 1,
        "avd": "Example_Reserved_AVD",
        "restoration": {
            "uninstall_package": "com.example.validation",
            "rotation": {
                "accelerometer_rotation": "1",
                "user_rotation": "0",
            },
            "network_enabled": True,
        },
    }
    request.update(overrides)
    return json.dumps(request)


def test_request_accepts_explicit_null_obligations() -> None:
    request = RecoveryRequest.from_json(
        request_json(
            restoration={
                "uninstall_package": None,
                "rotation": None,
                "network_enabled": None,
            }
        )
    )

    assert request.restoration.uninstall_package is None
    assert request.restoration.rotation is None
    assert request.restoration.network_enabled is None


def test_request_rejects_payload_larger_than_64_kib() -> None:
    payload = request_json(avd="A" * (64 * 1024))

    with pytest.raises(ValueError, match="invalid recovery request"):
        RecoveryRequest.from_json(payload)


@pytest.mark.parametrize(
    "package",
    [
        "com.example.app",
        "org.example_2.Validation",
    ],
)
def test_request_accepts_android_application_identifiers(package: str) -> None:
    request = RecoveryRequest.from_json(
        request_json(
            restoration={
                "uninstall_package": package,
                "rotation": None,
                "network_enabled": None,
            }
        )
    )

    assert request.restoration.uninstall_package == package


@pytest.mark.parametrize("package", ["", "com", "com..app", "com.1app", "com.app;id"])
def test_request_rejects_invalid_package_identifiers(package: str) -> None:
    with pytest.raises(ValueError, match="invalid recovery request"):
        RecoveryRequest.from_json(
            request_json(
                restoration={
                    "uninstall_package": package,
                    "rotation": None,
                    "network_enabled": None,
                }
            )
        )


@pytest.mark.parametrize(
    ("field", "values"),
    [
        ("accelerometer_rotation", ["0", "1", "null"]),
        ("user_rotation", ["0", "1", "2", "3", "null"]),
    ],
)
def test_rotation_accepts_only_saved_android_string_values(field: str, values: list[str]) -> None:
    for value in values:
        rotation = {"accelerometer_rotation": "1", "user_rotation": "0"}
        rotation[field] = value
        parsed = RecoveryRequest.from_json(
            request_json(
                restoration={
                    "uninstall_package": None,
                    "rotation": rotation,
                    "network_enabled": None,
                }
            )
        )
        assert getattr(parsed.restoration.rotation, field) == value


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("accelerometer_rotation", 1),
        ("accelerometer_rotation", "2"),
        ("user_rotation", 4),
        ("user_rotation", "4"),
    ],
)
def test_request_rejects_invalid_rotation_values(field: str, value: object) -> None:
    rotation: dict[str, object] = {
        "accelerometer_rotation": "1",
        "user_rotation": "0",
    }
    rotation[field] = value
    with pytest.raises(ValueError, match="invalid recovery request"):
        RecoveryRequest.from_json(
            request_json(
                restoration={
                    "uninstall_package": None,
                    "rotation": rotation,
                    "network_enabled": None,
                }
            )
        )


@pytest.mark.parametrize("network", [True, False, None])
def test_network_obligation_accepts_only_boolean_or_null(network: object) -> None:
    parsed = RecoveryRequest.from_json(
        request_json(
            restoration={
                "uninstall_package": None,
                "rotation": None,
                "network_enabled": network,
            }
        )
    )

    assert parsed.restoration.network_enabled is network


@pytest.mark.parametrize("network", [0, 1, "true", "false"])
def test_network_obligation_rejects_coercions(network: object) -> None:
    with pytest.raises(ValueError, match="invalid recovery request"):
        RecoveryRequest.from_json(
            request_json(
                restoration={
                    "uninstall_package": None,
                    "rotation": None,
                    "network_enabled": network,
                }
            )
        )


@pytest.mark.parametrize(
    "payload",
    [
        request_json(extra="not allowed"),
        request_json(schema_version=2),
        request_json(avd=None),
        request_json(restoration={"uninstall_package": None, "rotation": None}),
        '{"schema_version":1,"schema_version":1,"avd":"Example",'
        '"restoration":{"uninstall_package":null,"rotation":null,"network_enabled":null}}',
        "{not-json",
    ],
)
def test_request_rejects_unknown_coerced_duplicate_and_malformed_input(payload: str) -> None:
    with pytest.raises(ValueError, match="invalid recovery request"):
        RecoveryRequest.from_json(payload)


def test_request_failures_do_not_echo_input_or_validation_details() -> None:
    secret = "caller-secret-token-123"
    with pytest.raises(ValueError) as error:
        RecoveryRequest.from_json(request_json(secret=secret))

    assert str(error.value) == "invalid recovery request"
    assert secret not in str(error.value)
    assert "validation" not in str(error.value).lower()


def test_restoration_model_is_strict_without_coercion() -> None:
    with pytest.raises(ValidationError):
        RestorationRequest.model_validate(
            {
                "uninstall_package": None,
                "rotation": None,
                "network_enabled": 1,
            }
        )


def test_reply_serializes_public_contract_without_optional_identity() -> None:
    reply = RecoveryReply(
        ok=False,
        action=RecoveryAction.REFUSED,
        reason=RecoveryReason.STALE_GENERATION,
        restoration_complete=False,
        released=False,
    )

    assert reply.model_dump(mode="json", exclude_none=True) == {
        "schema_version": 1,
        "operation": "recover_owned",
        "ok": False,
        "action": "refused",
        "reason": "stale_generation",
        "restoration_complete": False,
        "released": False,
    }


def test_request_digest_is_stable_and_binds_each_authority_field(tmp_path) -> None:
    request = RecoveryRequest.from_json(request_json())
    folder = tmp_path / "owned"
    folder.mkdir()
    digest = recovery_request_digest(
        request,
        owner="approved-owner",
        expected_generation="generation-1",
        folder=folder,
    )

    assert digest == recovery_request_digest(
        request,
        owner="approved-owner",
        expected_generation="generation-1",
        folder=folder / ".",
    )
    assert len(digest) == 64
    assert digest != recovery_request_digest(
        request,
        owner="other-owner",
        expected_generation="generation-1",
        folder=folder,
    )
    assert digest != recovery_request_digest(
        request,
        owner="approved-owner",
        expected_generation="generation-2",
        folder=folder,
    )
    assert digest != recovery_request_digest(
        RecoveryRequest.from_json(request_json(avd="Other_AVD")),
        owner="approved-owner",
        expected_generation="generation-1",
        folder=folder,
    )

