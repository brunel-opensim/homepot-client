"""Contract tests for the device taxonomy and its catalog endpoint."""

from fastapi.testclient import TestClient
import pytest

from homepot.app.main import app
from homepot.app.schemas.device_taxonomy import (
    CATALOG_VERSION,
    LEGACY_DEVICE_TYPE_MAP,
    OS_FAMILIES,
    ROLE_LABELS,
    SUPPORT_MATRIX,
    catalog_payload,
    effective_capabilities,
    resolve_device_taxonomy,
    role_kind,
    validate_role_os,
)


def test_every_role_has_label_kind_and_platform() -> None:
    """Every role has a label, a kind and at least one supported platform."""
    kinds = {"function", "form_factor", "other"}
    for role, label in ROLE_LABELS.items():
        assert label.strip(), f"role {role!r} has no label"
        assert role_kind(role) in kinds, f"role {role!r} has an unknown kind"
        assert any(
            mode is not None for mode in SUPPORT_MATRIX[role].values()
        ), f"role {role!r} has no supported platform"


def test_every_family_appears_in_every_role_matrix() -> None:
    """Each role's matrix row names every OS family (a mode or explicitly absent)."""
    for role, platforms in SUPPORT_MATRIX.items():
        assert set(platforms.keys()) == set(
            OS_FAMILIES
        ), f"role {role!r} platforms {sorted(platforms)} != {OS_FAMILIES}"


def test_legacy_map_targets_known_roles() -> None:
    """Every legacy device_type maps to exactly one known role."""
    expected_legacy_keys = {
        "pos_terminal",
        "virtual_terminal",
        "kiosk",
        "signage",
        "tablet",
        "phone",
        "desktop",
        "laptop",
        "mobile_scanner",
        "printer",
        "iot_sensor",
        "industrial_controller",
        "gateway",
        "unknown",
    }
    assert set(LEGACY_DEVICE_TYPE_MAP) == expected_legacy_keys
    for source, target in LEGACY_DEVICE_TYPE_MAP.items():
        assert (
            target in ROLE_LABELS
        ), f"legacy {source!r} maps to unknown role {target!r}"


def test_effective_capabilities_never_exceed_role() -> None:
    """Effective capabilities are a subset of the role's declared capabilities."""
    from homepot.app.schemas.device_taxonomy import role_capabilities

    for role in ROLE_LABELS:
        declared = role_capabilities(role)
        for family in OS_FAMILIES:
            effective = effective_capabilities(role, family)
            assert set(effective) == set(declared)
            for key, value in effective.items():
                assert not (
                    value and not declared[key]
                ), f"{role}/{family} gains {key} beyond its declared capabilities"


def test_effective_capabilities_gated_by_command_execution() -> None:
    """Commands and os_actions are false on a family without command execution."""
    from homepot.app.schemas.device_taxonomy import family_capabilities

    for family in OS_FAMILIES:
        if family_capabilities(family).get("command_execution"):
            continue
        effective = effective_capabilities("pos", family)
        assert effective["commands"] is False
        assert effective["os_actions"] is False


def test_validate_role_os_accepts_and_rejects() -> None:
    """Validation accepts supported pairs and rejects the rest with clear text."""
    validate_role_os("pos", "windows")  # supported: no raise
    validate_role_os("printer", "windows")  # inventory is a supported mode

    cases = {
        "role_not_supported_on_os": ("pos", "ios"),
        "unknown_role": ("not_a_role", "windows"),
        "unknown_os_family": ("pos", "not_an_os"),
    }
    for message, (role, family) in cases.items():
        with pytest.raises(ValueError, match=f"^{message}$"):
            validate_role_os(role, family)


def test_catalog_payload_shape() -> None:
    """The catalog document carries version, families, roles and capabilities."""
    payload = catalog_payload()
    assert payload["version"] == CATALOG_VERSION
    assert payload["os_families"] == OS_FAMILIES
    assert len(payload["roles"]) == len(ROLE_LABELS)

    pos = next(r for r in payload["roles"] if r["key"] == "pos")
    assert pos["label"] == "POS Terminal"
    assert pos["kind"] == "function"
    assert pos["platforms"]["windows"]["mode"] == "agent"
    assert pos["platforms"]["macos"]["provisional"] is True
    assert "ios" not in pos["platforms"]
    assert set(payload["family_capabilities"]) == set(OS_FAMILIES)


def test_device_catalog_endpoint_returns_etag_catalog() -> None:
    """GET /api/v1/device-catalog is public, returns the catalog and an ETag."""
    client = TestClient(app)
    response = client.get("/api/v1/device-catalog")
    assert response.status_code == 200
    assert response.headers.get("ETag") == f'"{CATALOG_VERSION}"'
    body = response.json()
    assert body["version"] == CATALOG_VERSION
    assert any(role["key"] == "pos" for role in body["roles"])


def test_device_catalog_endpoint_honours_if_none_match() -> None:
    """A revalidating client with a matching ETag receives 304."""
    client = TestClient(app)
    first = client.get("/api/v1/device-catalog")
    etag = first.headers.get("ETag")
    assert etag

    second = client.get("/api/v1/device-catalog", headers={"If-None-Match": etag})
    assert second.status_code == 304


def test_catalog_payload_includes_legacy_map() -> None:
    """The catalog exposes the legacy device_type mapping for label lookups."""
    payload = catalog_payload()
    assert payload["legacy_device_types"] == LEGACY_DEVICE_TYPE_MAP
    assert payload["legacy_device_types"]["pos_terminal"] == "pos"


def test_resolve_device_taxonomy_derives_from_legacy_type() -> None:
    """A legacy type and OS resolve to role, family and management mode."""
    assert resolve_device_taxonomy("pos_terminal", "Windows 11") == (
        "pos",
        "windows",
        "agent",
    )
    assert resolve_device_taxonomy("kiosk", "Windows 11") == (
        "self_service_kiosk",
        "windows",
        "agent",
    )


def test_resolve_device_taxonomy_defaults_fixed_function_to_inventory() -> None:
    """A printer with no OS is inventory, never agent-managed."""
    assert resolve_device_taxonomy("printer", None) == ("printer", None, "inventory")


def test_resolve_device_taxonomy_prefers_explicit_role() -> None:
    """An explicit role wins over the legacy type mapping."""
    assert resolve_device_taxonomy("pos_terminal", "Windows 11", "kitchen_display") == (
        "kitchen_display",
        "windows",
        "agent",
    )


def test_phone_role_is_android_form_factor() -> None:
    """Phone is an Android agent-managed form factor only."""
    assert ROLE_LABELS["phone"] == "Phone"
    assert role_kind("phone") == "form_factor"
    validate_role_os("phone", "android")
    assert resolve_device_taxonomy("phone", "Android 17") == (
        "phone",
        "android",
        "agent",
    )
    for family in ("windows", "macos", "linux", "ios"):
        with pytest.raises(ValueError, match="^role_not_supported_on_os$"):
            validate_role_os("phone", family)
    payload = catalog_payload()
    phone = next(r for r in payload["roles"] if r["key"] == "phone")
    assert phone["platforms"] == {"android": {"mode": "agent"}}
    assert phone["capabilities"] == {
        "telemetry": True,
        "commands": True,
        "peripherals": True,
        "os_actions": True,
    }
