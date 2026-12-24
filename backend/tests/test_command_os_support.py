"""Tests for the canonical command OS-support and permission metadata."""

import asyncio
from typing import Any, Dict

import pytest

from homepot.agent.utils.command_poller import (
    COMMAND_TYPES,
    _check_permission,
)
from homepot.agent.utils.command_support import (
    AGENT_OS_FAMILIES,
    ANDROID_MANAGE_ACCESS_COMMANDS,
    COMMAND_OS_SUPPORT,
    COMMAND_PERMISSION_BY_OS,
    OS_FAMILIES,
    OS_FAMILY_LABELS,
    REQUIRED_PERMISSION,
    command_os_support_error,
    command_supported_on_os,
    os_family_label,
    permission_by_os_for_command,
    permission_for_command_on_os,
    required_permissions_for_command,
    supported_os_for_command,
    template_supported_on_os,
)
from homepot.app.ai_ops.compose_templates import COMPOSE_TEMPLATES


def test_every_command_type_has_explicit_os_support() -> None:
    """Every agent command type must have an explicit OS-support entry."""
    assert set(COMMAND_TYPES) == set(COMMAND_OS_SUPPORT)
    for command_type, supported in COMMAND_OS_SUPPORT.items():
        assert supported, f"{command_type} has no supported OS"
        assert set(supported) <= set(OS_FAMILIES)
        assert set(supported) <= set(AGENT_OS_FAMILIES)
        assert command_type in COMMAND_TYPES


def test_os_support_helpers_fail_closed_for_unknown_or_missing_os() -> None:
    """Unknown or missing OS families are not treated as supported."""
    assert command_supported_on_os("health_check", "Windows") is True
    assert command_supported_on_os("bootstrap_winget", "windows") is True
    assert command_supported_on_os("bootstrap_winget", "linux") is False
    assert command_supported_on_os("health_check", None) is False
    assert command_supported_on_os("health_check", "") is False
    assert command_supported_on_os("health_check", "ios") is False
    assert command_supported_on_os("not-a-command", "windows") is False
    assert supported_os_for_command("bootstrap_winget") == frozenset({"windows"})
    assert supported_os_for_command("not-a-command") == frozenset()


def test_os_support_error_messages_are_explicit() -> None:
    """Unsupported command/OS pairs and unknown OSes have explicit errors."""
    assert command_os_support_error("bootstrap_winget", "windows") is None
    linux_error = command_os_support_error("bootstrap_winget", "linux")
    assert linux_error == (
        "Command 'bootstrap_winget' is not supported on Linux "
        "(supported OS: Windows)"
    )
    android_error = command_os_support_error("run_command", "android")
    assert android_error is not None
    assert "not supported on Android" in android_error
    assert "Linux, macOS, Windows" in android_error
    unknown_error = command_os_support_error("ping", None)
    assert unknown_error is not None
    assert "operating system is unknown" in unknown_error
    assert set(OS_FAMILY_LABELS) == set(OS_FAMILIES)
    assert os_family_label("macos") == "macOS"
    assert os_family_label(None) == "unknown OS"


def test_android_manage_permission_mapping_is_canonical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Android Manage-tier commands resolve to manage_access in the matrix."""
    monkeypatch.setattr("homepot.agent.utils.command_poller.is_android", lambda: True)
    assert (
        REQUIRED_PERMISSION["restart"] == "root_access"
    ), "desktop permission should remain root_access"
    assert required_permissions_for_command("restart", os_family="android") == [
        "manage_access"
    ]
    assert required_permissions_for_command("restart") == ["root_access"]
    assert required_permissions_for_command("restart", is_android_device=True) == [
        "manage_access"
    ]

    assert REQUIRED_PERMISSION["run_command_unprivileged"] == "root_access"
    assert required_permissions_for_command(
        "run_command_unprivileged", os_family="android"
    ) == ["manage_access"]
    assert required_permissions_for_command(
        "run_command_unprivileged", os_family="windows"
    ) == ["root_access"]

    android_manage = {
        command_type
        for command_type, by_os in COMMAND_PERMISSION_BY_OS.items()
        if by_os.get("android") == "manage_access"
    }
    assert android_manage == set(ANDROID_MANAGE_ACCESS_COMMANDS)
    for command_type in ANDROID_MANAGE_ACCESS_COMMANDS:
        assert command_supported_on_os(command_type, "android")
        assert permission_for_command_on_os(command_type, "android") == "manage_access"
        assert permission_by_os_for_command(command_type)["android"] == "manage_access"
        assert _check_permission(command_type, {"manage_access": True}) is None
        assert _check_permission(command_type, {"root_access": True}) is not None


def test_every_template_declares_valid_os_support_and_permissions() -> None:
    """Templates declare only supported OSes and resolved per-OS permissions."""
    for key, template in COMPOSE_TEMPLATES.items():
        action = template["action"]
        supported = template["supportedOs"]
        assert supported, f"{key} has empty supportedOs"
        assert len(set(supported)) == len(supported), f"{key} has duplicate OSes"
        assert set(supported) <= set(OS_FAMILIES), f"{key} has unknown OS"
        assert set(supported) <= set(
            COMMAND_OS_SUPPORT[action]
        ), f"{key} claims OS unsupported by {action}"

        permission_by_os = template["permissionByOS"]
        assert set(permission_by_os) == set(supported), key
        for os_name, permission in permission_by_os.items():
            expected = permission_for_command_on_os(action, os_name)
            assert permission == expected, f"{key}/{os_name}"
            assert required_permissions_for_command(action, os_family=os_name) == [
                expected
            ]

        for field_name in ("defaultDataByOS", "descriptionByOS"):
            values: Dict[str, Any] = template.get(field_name, {})
            assert set(values) <= set(supported), f"{key} {field_name}"


def test_template_supported_on_os_helper() -> None:
    """Template filtering helper follows supportedOs and fails closed."""
    winget = COMPOSE_TEMPLATES["BOOTSTRAP_WINGET"]
    assert template_supported_on_os(winget, "windows") is True
    assert template_supported_on_os(winget, "android") is False
    assert template_supported_on_os(winget, None) is False
    android_tail = COMPOSE_TEMPLATES["TAIL_SYSTEM_LOG"]
    assert template_supported_on_os(android_tail, "linux") is True
    assert template_supported_on_os(android_tail, "android") is False


def test_os_specific_template_matrix_decisions() -> None:
    """Representative templates match the proposed OS matrix."""
    expected = {
        "RUN_COMMAND": ["windows", "macos", "linux"],
        "RUN_SCRIPT": ["windows", "macos", "linux"],
        "RUN_COMMAND_UNPRIVILEGED": ["windows", "macos", "linux", "android"],
        "BOOTSTRAP_WINGET": ["windows"],
        "INSTALL_PROGRAM": ["windows"],
        "LIST_INSTALLED_PROGRAMS": ["windows", "android"],
        "TAIL_SYSTEM_LOG": ["windows", "macos", "linux"],
        "DIAGNOSE_AGENT_SERVICE": ["windows"],
        "SET_WIFI_POLICY": ["windows"],
        "SET_SCREEN_LOCK_POLICY": ["windows", "android"],
        "COLLECT_SUPPORT_BUNDLE": ["windows", "macos", "linux", "android"],
        "SHUT_DOWN": ["windows", "macos", "linux"],
        "RESTART_SERVICE": ["windows", "macos", "linux"],
        "SET_SERVICE_STATE": ["windows", "macos", "linux"],
    }
    for key, supported in expected.items():
        assert COMPOSE_TEMPLATES[key]["supportedOs"] == supported, key

    assert "android" in COMPOSE_TEMPLATES["UPDATE_APP"]["permissionByOS"]
    assert (
        COMPOSE_TEMPLATES["UPDATE_APP"]["permissionByOS"]["android"] == "manage_access"
    )
    assert COMPOSE_TEMPLATES["UPDATE_APP"]["permissionByOS"]["windows"] == "root_access"


def test_os_specific_defaults_do_not_leak_windows_values() -> None:
    """Non-Windows supported OSes get OS-appropriate default payloads."""
    unprivileged = COMPOSE_TEMPLATES["RUN_COMMAND_UNPRIVILEGED"]
    assert unprivileged["defaultDataByOS"]["android"]["command"] == "id"

    start = COMPOSE_TEMPLATES["START_PROGRAM"]
    for os_name in ("windows", "macos", "linux"):
        path = start["defaultDataByOS"][os_name]["path"]
        assert path
        if os_name != "windows":
            assert "notepad" not in path.lower()

    stop = COMPOSE_TEMPLATES["STOP_PROGRAM"]
    for os_name in ("macos", "linux"):
        name = stop["defaultDataByOS"][os_name]["name"]
        assert "notepad" not in name.lower()

    service_state = COMPOSE_TEMPLATES["SET_SERVICE_STATE"]
    assert service_state["defaultDataByOS"]["linux"]["service_name"] == "cron"
    assert (
        service_state["defaultDataByOS"]["macos"]["service_name"] == "com.apple.syslogd"
    )
    assert (
        COMPOSE_TEMPLATES["RESTART_SERVICE"]["defaultDataByOS"]["macos"]["service_name"]
        == "com.apple.syslogd"
    )

    installed = COMPOSE_TEMPLATES["LIST_INSTALLED_PROGRAMS"]
    assert set(installed["descriptionByOS"]) == {"windows", "android"}
    assert "android" in COMPOSE_TEMPLATES["COLLECT_SUPPORT_BUNDLE"]["descriptionByOS"]


def test_compose_templates_endpoint_includes_os_metadata() -> None:
    """The compose-templates API response exposes OS and permission metadata."""
    from homepot.app.api.API_v1.Endpoints.AIEndpoint import get_compose_templates

    response = asyncio.run(get_compose_templates())
    templates = response["templates"]
    assert set(templates) == set(COMPOSE_TEMPLATES)
    for key, template in templates.items():
        assert "supportedOs" in template, key
        assert "permissionByOS" in template, key
        assert case_ok(template["supportedOs"])
        assert isinstance(template["permissionByOS"], dict)


def case_ok(supported: Any) -> bool:
    """Return True when supported is a non-empty list of OS family strings."""
    return (
        isinstance(supported, list)
        and bool(supported)
        and all(isinstance(item, str) and item in OS_FAMILIES for item in supported)
    )
