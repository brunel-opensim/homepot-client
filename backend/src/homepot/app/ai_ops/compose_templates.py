# flake8: noqa: E501
"""Compose Command templates shared between the Dashboard and the AI.

The Dashboard's Compose Command page (frontend/src/pages/Device/PushReview.jsx)
used to hard-code these presets. They now live here so the backend, the AI
system prompt, and the Dashboard all read from one source of truth. The
Dashboard fetches them via GET /api/v1/ai/compose-templates; the AI gets them
injected into its system prompt (see homepot.ai.system_knowledge).

Each template mirrors the shape consumed by PushReview:
    {
      "label": str,
      "action": str,           # ACTION_REGISTRY key
      "supportedOs": [str],    # subset of command_support OS families
      "permission": str,
      "permissionByOS": {os: str},     # decorated from command_support
      "defaultData": dict,
      "defaultDataByOS": {os: dict},   # optional
      "description": str,
      "descriptionByOS": {os: str},    # optional
    }
"""

from typing import Any, Dict

from homepot.agent.utils.command_support import (
    COMMAND_OS_SUPPORT,
    OS_FAMILIES,
    permission_by_os_for_command,
)

# Multi-line PowerShell probe for the Windows boot-time agent service. Kept as a
# module constant so the diagnostic template and its tests read the same text.
#
# This is the reason the template uses ``run_script`` rather than
# ``run_command``: the agent pipes ``script`` into
# ``powershell -NoProfile -NonInteractive -Command -`` over stdin
# (see ``_shell_for_scripts``), so every newline survives. A single-line
# ``command`` would be pasted into one statement and fail to parse.
#
# ``r"""`` rather than ``"""``: the script contains Windows paths
# (``\Homepot\agent-service.json``) whose backslashes must stay verbatim.
DIAGNOSE_AGENT_SERVICE_SCRIPT = r"""$ErrorActionPreference = 'Continue'
Write-Output '=== sc.exe qc HomepotAgent ==='
sc.exe qc HomepotAgent 2>&1 | Out-String
Write-Output '=== service object ==='
Get-CimInstance Win32_Service | Where-Object { $_.Name -eq 'HomepotAgent' } | Format-List Name,State,StartMode,StartName,PathName | Out-String
Write-Output '=== agent processes ==='
Get-Process homepot-agent-service,homepot-agent -ErrorAction SilentlyContinue | Format-Table Id,ProcessName,SessionId,StartTime -AutoSize | Out-String
Write-Output '=== install spec (agent-service.json) ==='
Get-Content "$env:PROGRAMDATA\Homepot\agent-service.json" -ErrorAction SilentlyContinue | Out-String
Write-Output '=== elevation task ==='
Get-ScheduledTask -TaskName HOMEPOT-Elevation -ErrorAction SilentlyContinue | Format-List TaskName,State | Out-String
Write-Output '=== user app events (last 40) ==='
Get-Content "$env:PROGRAMDATA\Homepot\app-events.json" -Tail 40 -ErrorAction SilentlyContinue | Out-String
Write-Output '=== service control manager events ==='
Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Service Control Manager'} -MaxEvents 300 -ErrorAction SilentlyContinue | Where-Object { $_.Message -match 'HomepotAgent' } | Select-Object -First 8 -Property TimeCreated,Id,Message | Format-List | Out-String
Write-Output '=== end ==='
"""

COMPOSE_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "RUN_COMMAND": {
        "label": "Run Command",
        "action": "run_command",
        "supportedOs": ["windows", "macos", "linux"],
        "group": "Run Commands",
        "permission": "root_access",
        "defaultData": {"command": "uname -a", "timeout_seconds": 30},
        "defaultDataByOS": {
            "windows": {"command": "systeminfo"},
            "macos": {"command": "sw_vers"},
        },
        "description": "Run a command with elevated privileges using the target device's shell (PowerShell on Windows, sh on macOS/Linux).",
    },
    "RUN_SCRIPT": {
        "label": "Run Script",
        "action": "run_script",
        "supportedOs": ["windows", "macos", "linux"],
        "group": "Run Commands",
        "permission": "root_access",
        "defaultData": {"script": "#!/bin/sh\nid", "timeout_seconds": 30},
        "defaultDataByOS": {
            "windows": {"script": "Get-Process | Select-Object -First 5 Name, Id, CPU"}
        },
        "description": "Run a script with elevated privileges using the target device's shell (PowerShell on Windows, POSIX sh on macOS/Linux).",
    },
    "RUN_COMMAND_UNPRIVILEGED": {
        "label": "Run Command (Unprivileged)",
        "action": "run_command_unprivileged",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Run Commands",
        "permission": "root_access",
        "defaultData": {"command": "ipconfig", "timeout_seconds": 30},
        "defaultDataByOS": {
            "windows": {"command": "ipconfig"},
            "linux": {"command": "uname -a"},
            "macos": {"command": "sw_vers"},
            "android": {"command": "id"},
        },
        "description": "Run a command as the unprivileged device user (no elevation, PowerShell on Windows, sh on macOS/Linux, app sandbox shell on Android). Requires Manage access.",
    },
    "APPLY_CONFIG": {
        "label": "Apply Configuration",
        "action": "update_config",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Configuration",
        "permission": "root_access",
        "defaultData": {"volume": 50, "brightness": 75},
        "description": "Update system settings. On desktop/server this needs root access; on Android the Manage grant applies media volume (AudioManager) and brightness (device owner or Modify system settings). Unsupported keys are reported per key.",
    },
    "REBOOT_SYSTEM": {
        "label": "Reboot System",
        "action": "restart",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "System",
        "permission": "root_access",
        "defaultData": {},
        "description": "Reboot the system the User App runs on. The reboot begins immediately. On Android this requires HOMEPOT Agent to be the device owner.",
    },
    "RESTART_AGENT": {
        "label": "Restart Agent",
        "action": "restart_agent",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Services & Agent",
        "permission": "root_access",
        "defaultData": {},
        "description": "Restart the agent process itself. The User App supervisor respawns it, briefly interrupting heartbeat and telemetry. Use for an online-but-misbehaving agent.",
    },
    "UPDATE_APP": {
        "label": "Update User App",
        "action": "update_app",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Services & Agent",
        "permission": "root_access",
        "defaultData": {},
        "description": "Update the HOMEPOT User App to the latest published release. The app checks the server-hosted feed, downloads, and restarts to install in one action. Briefly interrupts telemetry during the restart.",
    },
    "ROLLBACK_APP": {
        "label": "Roll Back User App",
        "action": "rollback_app",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Services & Agent",
        "permission": "root_access",
        "defaultData": {},
        "description": "Roll the HOMEPOT User App back to the previously served release. The app checks the server-hosted previous channel, downloads, and restarts to install the older version in one action. Use only when a newly installed release is broken.",
    },
    "UPDATE_FIRMWARE": {
        "label": "Update Firmware",
        "action": "update_config",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Configuration",
        "permission": "root_access",
        "defaultData": {
            "version": "2.4.0",
            "url": "https://homepot.cabera.com/firmware/demo-firmware-2.4.0.bin",
            "checksum": "sha256:a079d6bb4d884cc7571769ad5f6a79164324f93e894a68cfec88ae2ed6bf043e",
        },
        "description": "Download and verify the HomePot demo firmware artifact (hosted on the demo server). The artifact is staged and discarded; nothing is flashed. Replace the URL and checksum with a vendor artifact for real updates.",
    },
    "START_PROGRAM": {
        "label": "Start Program",
        "action": "start_program",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Programs",
        "permission": "root_access",
        "defaultData": {"path": "", "args": []},
        "defaultDataByOS": {
            "windows": {"path": "notepad.exe", "args": []},
            "macos": {"path": "/System/Applications/Calculator.app", "args": []},
            "linux": {"path": "/usr/bin/gedit", "args": []},
            "android": {"package": "com.example.app"},
        },
        "description": "Launch a program on the device in the background. Provide an absolute path (or a name on PATH) and optional arguments. On Android, provide the app package name (device owner required).",
    },
    "STOP_PROGRAM": {
        "label": "Stop Program",
        "action": "stop_program",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Programs",
        "permission": "root_access",
        "defaultData": {"name": "", "force": False},
        "defaultDataByOS": {
            "windows": {"name": "notepad.exe", "force": False},
            "macos": {"name": "Calculator", "force": False},
            "linux": {"name": "gedit", "force": False},
            "android": {"package": "com.example.app"},
        },
        "description": "Stop a running process by name or PID. Set force to terminate immediately. Critical system processes are never stopped. On Android, suspends the app package (device owner required); Start Program resumes it.",
    },
    "BOOTSTRAP_WINGET": {
        "label": "Bootstrap Winget (App Installer)",
        "action": "bootstrap_winget",
        "supportedOs": ["windows"],
        "group": "Programs",
        "permission": "root_access",
        "defaultData": {"timeout_seconds": 300},
        "description": "Ensure winget (App Installer) is installed on the Windows device. Run once per device before using Install/Update/Uninstall Program on Windows 10 builds where App Installer is missing.",
    },
    "INSTALL_PROGRAM": {
        "label": "Install Program",
        "action": "install_program",
        "supportedOs": ["windows"],
        "group": "Programs",
        "permission": "root_access",
        "defaultData": {"package": "Notepad++.Notepad++", "timeout_seconds": 300},
        "description": "Install a program on the Windows device via winget (silent, machine-wide).",
    },
    "UNINSTALL_PROGRAM": {
        "label": "Uninstall Program",
        "action": "uninstall_program",
        "supportedOs": ["windows"],
        "group": "Programs",
        "permission": "root_access",
        "defaultData": {"package": "Notepad++.Notepad++", "timeout_seconds": 300},
        "description": "Uninstall a program from the Windows device via winget (silent).",
    },
    "LIST_INSTALLED_PROGRAMS": {
        "label": "List Installed Programs",
        "action": "list_installed_programs",
        "supportedOs": ["windows", "android"],
        "group": "Diagnostics",
        "permission": "command_execution",
        "defaultData": {},
        "description": "List the programs installed on the device.",
        "descriptionByOS": {
            "windows": "List the programs installed on the Windows device with their install locations (from the registry). Use the location to find executables for Start/Stop Program.",
            "android": "List the launchable apps installed on the Android device with package names. Use the package name for Start/Stop Program and Set App Policy.",
        },
    },
    "UPDATE_PROGRAM": {
        "label": "Update Program",
        "action": "update_program",
        "supportedOs": ["windows"],
        "group": "Programs",
        "permission": "root_access",
        "defaultData": {"package": "Notepad++.Notepad++", "timeout_seconds": 300},
        "description": "Update a program on the Windows device via winget (silent).",
    },
    "UPGRADE_ALL_PROGRAMS": {
        "label": "Upgrade All Programs",
        "action": "upgrade_all_programs",
        "supportedOs": ["windows"],
        "group": "Programs",
        "permission": "root_access",
        "defaultData": {"timeout_seconds": 600},
        "description": "Upgrade all installed programs on the Windows device via winget (silent).",
    },
    "HEALTH_CHECK": {
        "label": "Health Check",
        "action": "health_check",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Diagnostics",
        "permission": "command_execution",
        "defaultData": {"tests": ["network", "storage", "memory"]},
        "description": "Execute self-tests (network/storage/memory) and report pass/fail.",
    },
    "LIST_PROCESSES": {
        "label": "List Processes",
        "action": "list_processes",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Diagnostics",
        "permission": "process_monitoring",
        "defaultData": {"max_results": 50, "sort_by": "cpu", "include_memory": True},
        "description": "List the running processes on the device.",
    },
    "LIST_CONNECTIONS": {
        "label": "List Network Connections",
        "action": "list_connections",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Diagnostics",
        "permission": "network_monitoring",
        "defaultData": {"filter_state": "ESTABLISHED", "limit": 100},
        "description": "List the device's active network connections.",
    },
    "LIST_DRIVES": {
        "label": "List Drives",
        "action": "list_drives",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Diagnostics",
        "permission": "command_execution",
        "defaultData": {},
        "description": "List mounted drives/volumes and their free space.",
    },
    "TAIL_SYSTEM_LOG": {
        "label": "Tail System Log",
        "action": "tail_system_log",
        "supportedOs": ["windows", "macos", "linux"],
        "group": "Diagnostics",
        "permission": "command_execution",
        "defaultData": {"lines": 50},
        "description": "Read the most recent OS error/warning events (Windows Event Log, journalctl, or macOS unified log).",
    },
    "DIAGNOSE_AGENT_SERVICE": {
        "label": "Diagnose Agent Service (Windows)",
        "action": "run_script",
        "supportedOs": ["windows"],
        "group": "Diagnostics",
        "permission": "root_access",
        "defaultData": {
            "script": DIAGNOSE_AGENT_SERVICE_SCRIPT,
            "timeout_seconds": 300,
        },
        "description": "Collect the boot-time agent service state in one pass: SCM registration and start mode, service account and binary path, running agent processes with their session, the install spec, the elevation task, the last 40 User App events, and recent Service Control Manager events. Windows only, runs elevated; use it when a device stops reporting after a reboot.",
    },
    "NETWORK_TEST": {
        "label": "Network Test",
        "action": "network_test",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Diagnostics",
        "permission": "network_monitoring",
        "defaultData": {"host": "example.com", "timeout_seconds": 10},
        "description": "Probe a host's connectivity (DNS, ping, optional TCP port).",
    },
    "LIST_SESSIONS": {
        "label": "List Sessions",
        "action": "list_sessions",
        "supportedOs": ["windows", "macos", "linux"],
        "group": "Diagnostics",
        "permission": "command_execution",
        "defaultData": {},
        "description": "List users currently logged into the device.",
    },
    "GET_SYSTEM_INFO": {
        "label": "Get System Info",
        "action": "get_system_info",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Diagnostics",
        "permission": "command_execution",
        "defaultData": {},
        "description": "Return a hardware/OS inventory snapshot (CPU, RAM, OS build, and on Windows serial/model/GPU).",
    },
    "GET_BATTERY_STATUS": {
        "label": "Get Battery Status",
        "action": "get_battery_status",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Diagnostics",
        "permission": "command_execution",
        "defaultData": {},
        "description": "Return battery charge percentage, charging state, and estimated time remaining. Useful for battery-powered POS devices.",
    },
    "SET_BATTERY_ALERT": {
        "label": "Set Battery Alert",
        "action": "set_battery_alert",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Policies",
        "permission": "command_execution",
        "defaultData": {
            "threshold_percent": 20,
            "action": "notify",
            "check_interval_minutes": 5,
        },
        "description": "Configure battery low-charge alert: threshold, action (notify/shutdown/log), and check interval.",
    },
    "SET_APP_POLICY": {
        "label": "Set App Policy",
        "action": "set_app_policy",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Policies",
        "permission": "root_access",
        "defaultData": {
            "mode": "blocklist",
            "apps": [{"name": "Example App", "process": "example"}],
            "enforce": True,
            "notify_user": True,
        },
        "defaultDataByOS": {
            "windows": {
                "apps": [{"name": "Example App", "process": "example.exe"}],
            },
            "macos": {
                "apps": [{"name": "Example App", "process": "example"}],
            },
            "linux": {
                "apps": [{"name": "Example App", "process": "example"}],
            },
            "android": {
                "mode": "blocklist",
                "apps": [{"name": "Example App", "package": "com.example.app"}],
                "enforce": True,
                "notify_user": False,
            },
        },
        "description": "Configure application allow/block policy. Block or allow specific apps by name/process. Kills running instances of blocked apps and persists the policy. On Android, device owner hides/unhides app packages.",
    },
    "SET_WIFI_POLICY": {
        "label": "Set Wi-Fi Policy",
        "action": "set_wifi_policy",
        "supportedOs": ["windows"],
        "group": "Policies",
        "permission": "root_access",
        "defaultData": {
            "mode": "allowlist",
            "networks": [
                {"ssid": "ApprovedNetwork", "security": "WPA2", "password": "secret"}
            ],
            "enforce": True,
            "auto_connect": True,
        },
        "description": "Configure Wi-Fi allow/block policy on Windows. Allowlist permits only approved SSIDs; blocklist blocks specific SSIDs. Disconnects from unauthorized networks.",
    },
    "SET_SCREEN_LOCK_POLICY": {
        "label": "Set Screen Lock Policy",
        "action": "set_screen_lock_policy",
        "supportedOs": ["windows", "android"],
        "group": "Policies",
        "permission": "root_access",
        "defaultData": {
            "timeout_minutes": 5,
            "require_password": True,
        },
        "description": "Configure screen lock: inactivity timeout before lock and whether a PIN/password is required to unlock. On Android, timeout needs device admin and require_password needs device owner.",
    },
    "COLLECT_SUPPORT_BUNDLE": {
        "label": "Collect Support Bundle",
        "action": "collect_support_bundle",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Diagnostics",
        "permission": "command_execution",
        "defaultData": {},
        "description": "Bundle hardware/OS, disk, process, and metrics snapshots into a single zip support artifact.",
        "descriptionByOS": {
            "android": "Bundle hardware/app-visible processes, drives, native Android metrics, battery status, and app-private logs/policies into a single zip support artifact.",
        },
    },
    "SCAN_FILESYSTEM": {
        "label": "Scan Filesystem",
        "action": "scan_filesystem",
        "supportedOs": ["windows", "macos", "linux"],
        "group": "Diagnostics",
        "permission": "root_access",
        "defaultData": {"path": "/var/homepot", "max_depth": 3, "include_sizes": True},
        "defaultDataByOS": {"windows": {"path": "C:\\ProgramData\\Homepot"}},
        "description": "Scan the system filesystem for files with elevated privileges.",
    },
    "SHUT_DOWN": {
        "label": "Shut Down System",
        "action": "shutdown",
        "supportedOs": ["windows", "macos", "linux"],
        "group": "System",
        "permission": "root_access",
        "defaultData": {},
        "description": "Shut down the system the User App runs on. The shutdown begins immediately. Not supported on Android (use Reboot System with a device owner).",
    },
    "DISK_CLEANUP": {
        "label": "Disk Cleanup",
        "action": "disk_cleanup",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "System",
        "permission": "command_execution",
        "defaultData": {"max_age_days": 7},
        "description": "Clear old temp files and caches from the system temp directory to reclaim disk space.",
    },
    "LOCK_SCREEN": {
        "label": "Lock Screen",
        "action": "lock_screen",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "System",
        "permission": "command_execution",
        "defaultData": {},
        "description": "Lock the terminal's screen (session lock). The person at the device unlocks it with their credentials.",
    },
    "RESTART_SERVICE": {
        "label": "Restart Service",
        "action": "restart_service",
        "supportedOs": ["windows", "macos", "linux"],
        "group": "Services & Agent",
        "permission": "root_access",
        "defaultData": {"service_name": "Spooler"},
        "defaultDataByOS": {
            "macos": {"service_name": "com.apple.syslogd"},
            "linux": {"service_name": "cron"},
        },
        "description": "Restart a named OS service (Windows service, launchd job on macOS, or systemd unit on Linux) with root privileges.",
    },
    "SET_SERVICE_STATE": {
        "label": "Set Service State",
        "action": "set_service_state",
        "supportedOs": ["windows", "macos", "linux"],
        "group": "Services & Agent",
        "permission": "root_access",
        "defaultData": {"service_name": "Spooler", "action": "start"},
        "defaultDataByOS": {
            "macos": {"service_name": "com.apple.syslogd", "action": "start"},
            "linux": {"service_name": "cron", "action": "start"},
        },
        "description": "Enable, disable, start, or stop a named OS service (Windows service, launchd job on macOS, or systemd unit on Linux) with root privileges.",
    },
    "NOTIFY_USER": {
        "label": "Notify User",
        "action": "notify_user",
        "supportedOs": ["windows", "macos", "linux", "android"],
        "group": "Services & Agent",
        "permission": "command_execution",
        "defaultData": {
            "title": "Notification from HOMEPOT",
            "message": "Please reboot the terminal.",
        },
        "description": "Show a message to the person at the device (operator-to-user channel).",
    },
}


def _validate_and_decorate_compose_templates() -> None:
    """Validate OS metadata and attach resolved per-OS permissions."""
    for key, template in COMPOSE_TEMPLATES.items():
        supported_raw = template.get("supportedOs")
        if not isinstance(supported_raw, list) or not supported_raw:
            raise ValueError(
                f"Compose template '{key}' must declare a non-empty supportedOs list"
            )
        if len(set(supported_raw)) != len(supported_raw):
            raise ValueError(
                f"Compose template '{key}' has duplicate supportedOs entries"
            )
        unknown_os = set(supported_raw) - set(OS_FAMILIES)
        if unknown_os:
            raise ValueError(
                f"Compose template '{key}' has unknown OS families: "
                f"{sorted(unknown_os)}"
            )
        action = str(template.get("action") or "")
        action_support = COMMAND_OS_SUPPORT.get(action)
        if action_support is None:
            raise ValueError(
                f"Compose template '{key}' references unknown action '{action}'"
            )
        unsupported = set(supported_raw) - set(action_support)
        if unsupported:
            raise ValueError(
                f"Compose template '{key}' claims unsupported OS families for "
                f"action '{action}': {sorted(unsupported)}"
            )
        for field_name in ("defaultDataByOS", "descriptionByOS"):
            values = template.get(field_name)
            if values is None:
                continue
            if not isinstance(values, dict):
                raise ValueError(
                    f"Compose template '{key}' field '{field_name}' must be a dict"
                )
            extra_os = set(values) - set(supported_raw)
            if extra_os:
                raise ValueError(
                    f"Compose template '{key}' field '{field_name}' has OS "
                    f"entries outside supportedOs: {sorted(extra_os)}"
                )
        resolved_permissions = permission_by_os_for_command(action)
        template["permissionByOS"] = {
            os_name: resolved_permissions[os_name]
            for os_name in supported_raw
            if os_name in resolved_permissions
        }
        if len(template["permissionByOS"]) != len(supported_raw):
            missing_permissions = set(supported_raw) - set(template["permissionByOS"])
            raise ValueError(
                f"Compose template '{key}' is missing resolved permissions for: "
                f"{sorted(missing_permissions)}"
            )


_validate_and_decorate_compose_templates()


def compose_templates_reference() -> str:
    """Render the templates as a human-readable reference for the AI system prompt."""
    lines = [
        "[COMPOSE COMMAND TEMPLATES]",
        "The Dashboard's Compose Command page offers these presets. When a technician asks for a payload, reference the matching template (label + default params) or provide the raw JSON.",
        "",
    ]
    for key, t in COMPOSE_TEMPLATES.items():
        lines.append(f"- {t['label']} ({key}) -> action: {t['action']}")
        lines.append(f"  default params: {t['defaultData']}")
        if t.get("defaultDataByOS"):
            lines.append(f"  OS overrides: {t['defaultDataByOS']}")
        lines.append(f"  {t['description']}")
        lines.append("")
    return "\n".join(lines)
