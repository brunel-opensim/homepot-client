"""Canonical command OS-support and permission metadata.

This module is the single source of truth for:

- which OS families each command type can execute on;
- the base permission key for each command;
- per-OS permission overrides (for example Android Manage-tier commands using
  ``manage_access`` instead of ``root_access``);
- helpers used by Compose templates, the backend, and the agent.

It is intentionally stdlib-only so it can be staged into the embedded Android
runtime without importing backend or FastAPI modules.
"""

from __future__ import annotations

from typing import Any, Dict, FrozenSet, Mapping, Optional, Tuple

OS_FAMILIES: Tuple[str, ...] = ("windows", "macos", "linux", "android", "ios")
OS_FAMILY_LABELS: Dict[str, str] = {
    "windows": "Windows",
    "macos": "macOS",
    "linux": "Linux",
    "android": "Android",
    "ios": "iOS",
}

# OS families with a supported HOMEPOT agent runtime today. iOS devices are
# inventory-only until an iOS agent exists, so no commands are supported there.
AGENT_OS_FAMILIES: FrozenSet[str] = frozenset({"windows", "macos", "linux", "android"})

_WINDOWS_ONLY: FrozenSet[str] = frozenset({"windows"})
_DESKTOP_ONLY: FrozenSet[str] = frozenset({"windows", "macos", "linux"})

# Command types and the OS families on which their handler is supported.
# This matrix is intentionally conservative: partial handlers remain excluded
# until their follow-up implementation PRs add coverage and tests.
COMMAND_OS_SUPPORT: Dict[str, FrozenSet[str]] = {
    "ping": AGENT_OS_FAMILIES,
    "health_check": AGENT_OS_FAMILIES,
    "request_permission": AGENT_OS_FAMILIES,
    "restart": AGENT_OS_FAMILIES,
    "restart_agent": AGENT_OS_FAMILIES,
    "restart_service": frozenset({"windows", "macos", "linux"}),
    "set_service_state": frozenset({"windows", "macos", "linux"}),
    "run_command": _DESKTOP_ONLY,
    "run_script": _DESKTOP_ONLY,
    "shutdown": _DESKTOP_ONLY,
    "lock_screen": AGENT_OS_FAMILIES,
    "status_request": AGENT_OS_FAMILIES,
    "update_config": AGENT_OS_FAMILIES,
    "update_app": AGENT_OS_FAMILIES,
    "rollback_app": AGENT_OS_FAMILIES,
    "list_processes": AGENT_OS_FAMILIES,
    "list_connections": AGENT_OS_FAMILIES,
    "list_drives": AGENT_OS_FAMILIES,
    "tail_system_log": _DESKTOP_ONLY,
    "network_test": AGENT_OS_FAMILIES,
    "list_sessions": _DESKTOP_ONLY,
    "get_system_info": AGENT_OS_FAMILIES,
    "get_battery_status": AGENT_OS_FAMILIES,
    "set_battery_alert": AGENT_OS_FAMILIES,
    "set_app_policy": AGENT_OS_FAMILIES,
    "set_wifi_policy": _WINDOWS_ONLY,
    "set_screen_lock_policy": frozenset({"windows", "android"}),
    "notify_user": AGENT_OS_FAMILIES,
    "collect_support_bundle": AGENT_OS_FAMILIES,
    "disk_cleanup": AGENT_OS_FAMILIES,
    "scan_filesystem": _DESKTOP_ONLY,
    "run_command_unprivileged": AGENT_OS_FAMILIES,
    "install_program": _WINDOWS_ONLY,
    "uninstall_program": _WINDOWS_ONLY,
    "list_installed_programs": frozenset({"windows", "android"}),
    "update_program": _WINDOWS_ONLY,
    "upgrade_all_programs": _WINDOWS_ONLY,
    "start_program": AGENT_OS_FAMILIES,
    "stop_program": AGENT_OS_FAMILIES,
    "bootstrap_winget": _WINDOWS_ONLY,
}

# Each command type requires a specific device_permission key. Commands that
# execute, modify, or reboot/shut down the host system are gated on the
# owner-facing "root_access" grant; read-only management (diagnostics,
# monitoring) is gated on the "manage" group keys.
REQUIRED_PERMISSION: Dict[str, str] = {
    "health_check": "command_execution",
    "restart": "root_access",
    "restart_agent": "root_access",
    "restart_service": "root_access",
    "set_service_state": "root_access",
    "run_command": "root_access",
    "run_script": "root_access",
    "shutdown": "root_access",
    "lock_screen": "command_execution",
    "update_config": "root_access",
    "update_app": "root_access",
    "rollback_app": "root_access",
    "list_processes": "process_monitoring",
    "list_connections": "network_monitoring",
    "list_drives": "command_execution",
    "tail_system_log": "command_execution",
    "network_test": "network_monitoring",
    "list_sessions": "command_execution",
    "get_system_info": "command_execution",
    "get_battery_status": "command_execution",
    "set_battery_alert": "command_execution",
    "set_app_policy": "root_access",
    "set_wifi_policy": "root_access",
    "set_screen_lock_policy": "root_access",
    "notify_user": "command_execution",
    "collect_support_bundle": "command_execution",
    "disk_cleanup": "command_execution",
    "scan_filesystem": "root_access",
    "run_command_unprivileged": "root_access",
    "install_program": "root_access",
    "uninstall_program": "root_access",
    "list_installed_programs": "command_execution",
    "update_program": "root_access",
    "upgrade_all_programs": "root_access",
    "start_program": "root_access",
    "stop_program": "root_access",
    "bootstrap_winget": "root_access",
}

# Commands implemented through Android non-root native APIs and therefore
# gated on Android's Manage-tier ``manage_access`` consent instead of
# root_access.
ANDROID_MANAGE_ACCESS_COMMANDS: FrozenSet[str] = frozenset(
    {
        "update_app",
        "rollback_app",
        "restart",
        "restart_agent",
        "update_config",
        "set_screen_lock_policy",
        "set_app_policy",
        "start_program",
        "stop_program",
        "run_command_unprivileged",
    }
)

# Per-OS permission overrides. Commands not listed here use
# REQUIRED_PERMISSION on supported OS families.
COMMAND_PERMISSION_BY_OS: Dict[str, Dict[str, str]] = {
    command_type: {"android": "manage_access"}
    for command_type in ANDROID_MANAGE_ACCESS_COMMANDS
}


def command_supported_on_os(
    command_type: str,
    os_family: Optional[str],
) -> bool:
    """Return whether ``command_type`` is supported on ``os_family``.

    Unknown or missing OS families fail closed and return False.
    """
    if not os_family:
        return False
    normalized = str(os_family).strip().lower()
    return normalized in COMMAND_OS_SUPPORT.get(command_type, frozenset())


def supported_os_for_command(command_type: str) -> FrozenSet[str]:
    """Return the supported OS families for ``command_type``."""
    return COMMAND_OS_SUPPORT.get(command_type, frozenset())


def os_family_label(os_family: Optional[str]) -> str:
    """Return a human-readable label for an OS family key."""
    normalized = str(os_family).strip().lower() if os_family else ""
    return OS_FAMILY_LABELS.get(normalized, normalized or "unknown OS")


def command_os_support_error(
    command_type: str,
    os_family: Optional[str],
) -> Optional[str]:
    """Return an explicit error when a command is unsupported on an OS.

    Returns ``None`` when the command is supported on the given OS family.
    Missing/unknown OS families fail closed with an explicit message.
    """
    if not os_family:
        return (
            f"Command '{command_type}' cannot be executed: operating system "
            "is unknown; command/OS support cannot be verified"
        )
    normalized = str(os_family).strip().lower()
    if command_supported_on_os(command_type, normalized):
        return None
    supported = sorted(supported_os_for_command(command_type))
    supported_labels = (
        ", ".join(os_family_label(item) for item in supported) if supported else "none"
    )
    return (
        f"Command '{command_type}' is not supported on "
        f"{os_family_label(normalized)} (supported OS: {supported_labels})"
    )


def permission_for_command_on_os(
    command_type: str,
    os_family: Optional[str],
) -> Optional[str]:
    """Return the permission key needed for a command on an OS family."""
    normalized = str(os_family).strip().lower() if os_family else None
    if normalized:
        override = COMMAND_PERMISSION_BY_OS.get(command_type, {}).get(normalized)
        if override:
            return override
    return REQUIRED_PERMISSION.get(command_type)


def permission_by_os_for_command(command_type: str) -> Dict[str, str]:
    """Return resolved permissions for each supported OS family."""
    resolved: Dict[str, str] = {}
    for os_name in OS_FAMILIES:
        if not command_supported_on_os(command_type, os_name):
            continue
        permission = permission_for_command_on_os(command_type, os_name)
        if permission:
            resolved[os_name] = permission
    return resolved


def required_permissions_for_command(
    command_type: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    os_family: Optional[str] = None,
    is_android_device: bool = False,
) -> list[str]:
    """Return every user grant required to execute a command.

    On Android, commands implemented through non-root native APIs use the
    Manage-tier ``manage_access`` consent instead of root_access. Commands
    Android cannot perform remain root-gated unless explicitly mapped; the
    caller must enforce command/OS support first with
    :func:`command_os_support_error` and fail closed when the OS is unknown.

    ``payload`` is accepted for backwards compatibility and future
    payload-dependent permissions.
    """
    effective_os = os_family
    if effective_os is None and is_android_device:
        effective_os = "android"
    if effective_os is not None:
        override = COMMAND_PERMISSION_BY_OS.get(command_type, {}).get(
            str(effective_os).strip().lower()
        )
        if override:
            return [override]
    required: list[str] = []
    base_permission = REQUIRED_PERMISSION.get(command_type)
    if base_permission:
        required.append(base_permission)
    return required


def template_supported_on_os(
    template: Mapping[str, Any],
    os_family: Optional[str],
) -> bool:
    """Return whether a Compose template is supported on ``os_family``."""
    if not os_family:
        return False
    normalized = str(os_family).strip().lower()
    supported = template.get("supportedOs") or ()
    return normalized in supported


__all__ = [
    "AGENT_OS_FAMILIES",
    "ANDROID_MANAGE_ACCESS_COMMANDS",
    "COMMAND_OS_SUPPORT",
    "COMMAND_PERMISSION_BY_OS",
    "OS_FAMILIES",
    "OS_FAMILY_LABELS",
    "REQUIRED_PERMISSION",
    "command_os_support_error",
    "command_supported_on_os",
    "os_family_label",
    "permission_by_os_for_command",
    "permission_for_command_on_os",
    "required_permissions_for_command",
    "supported_os_for_command",
    "template_supported_on_os",
]
