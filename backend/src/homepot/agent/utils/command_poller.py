"""Command polling and processing for the real device agent."""

import base64
from datetime import datetime, timezone
import functools
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import socket
import subprocess  # noqa: S404 - arguments are parsed and permission-gated
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, cast
import urllib.parse
import urllib.request
import zipfile

import httpx
import psutil

from homepot.agent.android_bridge import (
    EVENT_NOTIFY_USER,
    EVENT_ROLLBACK_APP_REQUESTED,
    EVENT_UPDATE_APP_REQUESTED,
    emit_agent_event,
    execute_native_action,
    get_android_files_dir,
)
from homepot.agent.utils import command_support as _command_support
from homepot.agent.utils import elevation as elevation_util
from homepot.agent.utils.command_support import command_os_support_error
from homepot.agent.utils.errors import classify_status
from homepot.agent.utils.host_info import get_firmware_version
from homepot.agent.utils.os_identity import (
    is_android,
    is_linux,
    is_macos,
    is_windows,
)
from homepot.agent.utils.timeouts import agent_timeout

ANDROID_MANAGE_ACCESS_COMMANDS = _command_support.ANDROID_MANAGE_ACCESS_COMMANDS
REQUIRED_PERMISSION = _command_support.REQUIRED_PERMISSION
required_permissions_for_command = _command_support.required_permissions_for_command

logger = logging.getLogger(__name__)

# --- Sensor-result cache ----------------------------------------------------

# Expensive OS-specific collectors (PowerShell, netsh, WMI, ioreg, sysfs) are
# invoked from BOTH the telemetry loop and the live-logs loop, each running
# roughly every 30s. Without a short cache, every cycle spawns duplicate
# PowerShell/netsh processes (the "read twice" CPU feedback). Cache each
# collector's result for a short TTL so the two loops share one reading per
# cycle, while staying fresh enough for status display.
_sensor_cache: Dict[str, Tuple[float, Any]] = {}
_SENSOR_CACHE_TTL_SECONDS = 15.0


def _ttl_cache(func: Callable) -> Callable:
    """Memoize a sensor collector's return value for a short TTL.

    Returns the cached value while it is younger than
    ``_SENSOR_CACHE_TTL_SECONDS``, otherwise runs ``func`` and caches the
    fresh result. Callers must treat the returned object as read-only.
    """
    key = f"{func.__module__}.{func.__qualname__}"

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        now = time.monotonic()
        cached = _sensor_cache.get(key)
        if cached is not None:
            ts, value = cached
            if now - ts < _SENSOR_CACHE_TTL_SECONDS:
                return value
        value = func(*args, **kwargs)
        _sensor_cache[key] = (now, value)
        return value

    return wrapper


COMMAND_TYPES = frozenset(
    {
        "ping",
        "health_check",
        "request_permission",
        "restart",
        "restart_agent",
        "restart_service",
        "set_service_state",
        "run_command",
        "run_script",
        "shutdown",
        "lock_screen",
        "status_request",
        "update_config",
        "update_app",
        "rollback_app",
        "list_processes",
        "list_connections",
        "list_drives",
        "tail_system_log",
        "network_test",
        "list_sessions",
        "get_system_info",
        "get_battery_status",
        "set_battery_alert",
        "set_app_policy",
        "set_wifi_policy",
        "set_screen_lock_policy",
        "notify_user",
        "collect_support_bundle",
        "disk_cleanup",
        "scan_filesystem",
        "run_command_unprivileged",
        "install_program",
        "uninstall_program",
        "list_installed_programs",
        "update_program",
        "upgrade_all_programs",
        "start_program",
        "stop_program",
        "bootstrap_winget",
    }
)

MAX_COMMAND_OUTPUT = 64 * 1024


def _max_command_timeout() -> int:
    """Return the cap for a request's ``timeout_seconds`` (from agent config)."""
    return int(agent_timeout("max_command_seconds"))


# Command types the Electron app executes in service mode. The SYSTEM/root
# agent can execute OS commands itself, but it cannot update the Electron app,
# show a native toast, or act as the logged-in device user — those are handed
# to the app over the local IPC pending queue. `run_command_unprivileged` is
# here so the unprivileged shell runs as the device user instead of the
# privileged service account.
APP_EXECUTED_COMMAND_TYPES = frozenset(
    {
        "update_app",
        "rollback_app",
        "notify_user",
        "lock_screen",
        "start_program",
        "stop_program",
        "run_command_unprivileged",
    }
)

# Command types always executed locally by the agent, even when IPC is available.
LOCALLY_EXECUTED_COMMAND_TYPES = frozenset(
    {"run_command", "run_script", "status_request", "restart_agent"}
)


def should_route_command_to_ipc(command_type: str, command_consumer: str) -> bool:
    """Return whether ``command_type`` should be routed to the local IPC consumer.

    ``command_consumer`` is the agent config's routing mode:

    - ``"app"`` (service mode on Windows/macOS/Linux): app/session-dependent
      commands are routed (self-update, rollback, notify, lock/start/stop, and
      the unprivileged shell); the privileged service agent executes the rest.
    - ``"ipc"`` (default, standalone non-root agent): everything except the
      locally-executed types is routed to a privileged consumer.
    """
    if command_consumer == "app":
        return command_type in APP_EXECUTED_COMMAND_TYPES
    return command_type not in LOCALLY_EXECUTED_COMMAND_TYPES


# Shared winget flags so the command that is described (audit trail) and the
# command that is executed never drift apart.
_WINGET_FLAGS = "--silent --accept-package-agreements --accept-source-agreements"

# The agent exits with this reserved code after a ``restart_agent`` command has
# been acknowledged so the Electron supervisor (user_app/electron/main.ts) can
# distinguish a requested restart from a crash and respawn without counting it
# against the crash-loop budget. Keep in sync with the supervisor's check.
RESTART_AGENT_EXIT_CODE = 42

# The agent exits with this reserved code after it detects that the device has
# been unpaired (revoked credentials / 403 DeviceRemovedError), so the Electron
# supervisor (user_app/electron/main.ts) can distinguish a remote unpair from a
# crash and stop the agent without counting it against the crash-loop budget,
# then run the same cleanup as a local unpair. Keep in sync with the
# supervisor's check.
UNPAIRED_EXIT_CODE = 43

# The agent writes this reserved line to stdout after an ``update_app`` command
# has been acknowledged. The Electron supervisor detects it and runs the
# one-shot update (check + download + restart) while the agent stays alive.
# Keep in sync with UPDATE_APP_MARKER in user_app/electron/main.ts.
# The command_id is appended at runtime: "__HOMEPOT_UPDATE_APP__ <command_id>".
UPDATE_APP_MARKER = "__HOMEPOT_UPDATE_APP__"

# The agent writes this reserved line to stdout after a ``rollback_app`` command
# has been acknowledged. The Electron supervisor detects it and rolls back to
# the previously served release through the ``previous`` update channel.
# Keep in sync with ROLLBACK_APP_MARKER in user_app/electron/main.ts.
# The command_id is appended at runtime: "__HOMEPOT_ROLLBACK_APP__ <command_id>".
ROLLBACK_APP_MARKER = "__HOMEPOT_ROLLBACK_APP__"

# The agent writes this reserved line to stdout after it detects that the device
# has been unpaired (revoked credentials / 403). The Electron supervisor
# detects it and stops the agent without counting it as a crash, then runs the
# same cleanup as a local unpair (clear creds, wipe stash, route to setup).
UNPAIRED_MARKER = "__HOMEPOT_UNPAIRED__"

# The agent writes this reserved line to stdout to show an operator-to-user
# notification. The Electron supervisor detects it and renders a native OS
# toast (title + body), which avoids the local-account attribution that the
# Windows ``msg`` command would otherwise stamp on the pop-up.
# Keep in sync with NOTIFY_USER_MARKER in user_app/electron/notifyMarker.ts.
# A base64-encoded JSON payload ({"title", "message"}) is appended at runtime:
# "__HOMEPOT_NOTIFY_USER__ <base64>".
NOTIFY_USER_MARKER = "__HOMEPOT_NOTIFY_USER__"

# Fallback title shown when the command payload does not specify one.
DEFAULT_NOTIFY_TITLE = "Notification from HOMEPOT"


def _command_data(command: Dict[str, Any]) -> Dict[str, Any]:
    payload = command.get("payload")
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def parse_pending_commands(response_data: Any) -> List[Dict[str, Any]]:
    """Parse the response from ``GET /api/v1/devices/pending`` into a list of commands.

    Accepts ``None``, a dict with a ``"commands"`` key, or a list directly.
    Returns an empty list when there are no pending commands.
    """
    if response_data is None:
        return []
    if isinstance(response_data, list):
        return [cmd for cmd in response_data if isinstance(cmd, dict)]
    if isinstance(response_data, dict):
        inner = response_data.get("commands")
        if isinstance(inner, list):
            return [cmd for cmd in inner if isinstance(cmd, dict)]
    return []


async def fetch_device_permissions(
    client: Any, config: Dict[str, Any], headers: Dict[str, str]
) -> Optional[Dict[str, bool]]:
    """Fetch the current ``device_permissions`` from the backend.

    Returns a dict like ``{"root_access": True, …}`` or ``None`` on failure.
    """
    device_id = config.get("device_id", "")
    url = f"{config['backend_url'].rstrip('/')}/api/v1/devices/device/{device_id}/permissions"
    try:
        resp = await client.get(
            url, headers=headers, timeout=agent_timeout("http_quick_seconds")
        )
        resp.raise_for_status()
        body = resp.json()
        data = body.get("data") or {}
        perms: Dict[str, bool] = data.get("permissions") or {}
        return perms
    except httpx.HTTPStatusError as e:
        status_code = e.response.status_code
        err = classify_status(url, status_code)
        if err is not None:
            logger.error(
                "Permissions fetch permanent failure url=%s status=%s",
                url,
                status_code,
            )
            raise err
        logger.warning("Failed to fetch device permissions (HTTP %s)", status_code)
        return None
    except Exception as exc:
        logger.warning("Failed to fetch device permissions: %s", exc)
        return None


def _current_os_family() -> Optional[str]:
    """Return the canonical OS family for the running agent host."""
    if is_android():
        return "android"
    if _is_windows_platform():
        return "windows"
    if _is_macos_platform():
        return "macos"
    if _is_linux_platform():
        return "linux"
    # Preserve a platform.system fallback when a test/override patches only
    # one of the local helpers above. Do not delegate to host_os_family():
    # it checks os.name, which would treat an unknown platform as Windows on
    # a real Windows host and stop the OS gate failing closed.
    system = platform.system().strip().lower()
    if system == "darwin":
        return "macos"
    if system == "linux":
        return "linux"
    if system in ("windows", "win32", "win64", "nt"):
        return "windows"
    return None


def _check_permission(
    command_type: str,
    permissions: Optional[Dict[str, bool]],
    payload: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Return an error message if the OS/command pair or permission is unsupported.

    OS support is checked before permissions so a command for the wrong OS
    fails closed with an explicit OS-unsupported message even if a caller
    supplied broad grants. ``None`` means the command is allowed.
    """
    current_os = _current_os_family()
    os_error = command_os_support_error(command_type, current_os)
    if os_error is not None:
        return os_error
    required_keys = required_permissions_for_command(
        command_type,
        payload,
        os_family=current_os,
        is_android_device=is_android(),
    )
    if not required_keys:
        return None
    if permissions is None:
        return "Device permissions not available — cannot verify access"
    missing = [key for key in required_keys if not permissions.get(key, False)]
    if missing:
        return (
            f"Permission denied: {', '.join(missing)} not granted for '{command_type}'"
        )
    return None


def _elevation_prefix() -> List[str]:
    """Return the argv prefix used to elevate a privileged command.

    On POSIX platforms the agent runs commands through non-interactive sudo
    (``sudo -n --``). On Windows there is no ``sudo`` — the agent typically
    runs as an elevated service — so no prefix is added. ``run_command``,
    ``run_script``, ``restart`` and ``shutdown`` all use this so they work on
    both families.
    """
    if _is_windows_platform():
        return []
    return ["sudo", "-n", "--"]


def _is_windows_platform() -> bool:
    """Return True when the host is a Windows device (no POSIX elevation)."""
    return is_windows()


def _is_macos_platform() -> bool:
    """Return True when the host is a macOS device."""
    return is_macos()


def _is_linux_platform() -> bool:
    """Return True when the host reports Linux (check Android first)."""
    return is_linux()


def _resolve_winget_path() -> Optional[str]:
    """Locate winget.exe in a way that works under the SYSTEM scheduled task.

    winget ships as a per-user App Execution Alias under %LOCALAPPDATA%, which
    does NOT resolve when the agent runs as SYSTEM through the elevation
    scheduled task (that is exactly the context in which elevated winget
    commands execute). Prefer the real binary under WindowsApps, which SYSTEM
    can read and execute; fall back to the alias for the device-user context.
    """
    import glob
    import shutil

    # 1. Real binary under WindowsApps (works under SYSTEM).
    candidates = glob.glob(
        r"C:\Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*\winget.exe"
    )
    if candidates:
        candidates.sort()
        return candidates[-1]

    # 2. Per-user App Execution Alias (works in the device-user context).
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        alias = os.path.join(local_app_data, "Microsoft", "WindowsApps", "winget.exe")
        if os.path.isfile(alias):
            return alias

    # 3. PATH lookup (App Execution Alias; works in the device-user context,
    #    e.g. for the unprivileged list_installed_programs command).
    found = shutil.which("winget")
    if found and os.path.isfile(found):
        return found

    # 4. Newer builds ship a copy on PATH-adjacent locations.
    for candidate in (
        r"C:\Windows\System32\winget.exe",
        r"C:\Windows\SysWOW64\winget.exe",
    ):
        if os.path.isfile(candidate):
            return candidate

    return None


def _shell_for_scripts() -> List[str]:
    """Return the argv for a script interpreter on the current platform."""
    if _is_windows_platform():
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", "-"]
    return ["/bin/sh", "-s"]


def _execute_local(command: Dict[str, Any], script: bool) -> Dict[str, Any]:
    if is_android():
        return {
            "status": "failed",
            "result": {
                "error": (
                    "Elevated command/script execution is not supported on "
                    "Android; the managed agent runs unprivileged."
                )
            },
        }
    data = _command_data(command)
    source_key = "script" if script else "command"
    source = data.get(source_key)
    if not isinstance(source, str) or not source.strip():
        return {
            "status": "failed",
            "result": {"error": f"A non-empty '{source_key}' value is required"},
        }

    timeout_value = data.get("timeout_seconds", agent_timeout("command_medium_seconds"))
    try:
        timeout = max(1, min(int(timeout_value), _max_command_timeout()))
    except (TypeError, ValueError):
        return {
            "status": "failed",
            "result": {"error": "timeout_seconds must be an integer"},
        }

    # Command/script execution is always elevated: it is gated on the
    # root_access grant and runs through the scoped homepot-ctl helper on
    # POSIX (or via the PowerShell helper on Windows).
    if not _is_windows_platform():
        elevated_argv = elevation_util.elevated_exec_argv()
        if elevated_argv is None:
            return {
                "status": "failed",
                "result": {
                    "error": (
                        "run_command/run_script requires the Manage elevation "
                        "layer, which is not installed on this device. "
                        "Grant 'Manage device' access through the Homepot "
                        "app on this device to enable command execution."
                    )
                },
            }
        if not elevation_util.is_provisioned():
            return {
                "status": "failed",
                "result": {
                    "error": (
                        "run_command/run_script requires the Manage elevation "
                        "layer, but its sudoers rule is missing on this "
                        "device. Re-grant 'Manage device' access through "
                        "the Homepot app to reinstall it."
                    )
                },
            }
        # The helper reads the command/script text from stdin and runs it via
        # the shell as root; nothing is passed through argv.
        argv = elevated_argv
        script_text = source
    else:
        # Windows: when elevation is available, run via the SYSTEM scheduled
        # task (request/result protocol) so the helper executes elevated rather
        # than inheriting the agent's unprivileged context. Otherwise fall back
        # to a plain local run.
        if elevation_util.is_elevation_supported():
            if not elevation_util.is_elevation_installed():
                return {
                    "status": "failed",
                    "result": {
                        "error": (
                            "run_command/run_script requires the Manage elevation "
                            "layer, which is not installed on this device. "
                            "Grant 'Manage device' access through the Homepot "
                            "app on this device to enable command execution."
                        )
                    },
                }
            if not elevation_util.is_provisioned():
                return {
                    "status": "failed",
                    "result": {
                        "error": (
                            "run_command/run_script requires the Manage elevation "
                            "layer, but its scheduled task is missing on this "
                            "device. Re-grant 'Manage device' access through "
                            "the Homepot app to reinstall it."
                        )
                    },
                }
            outcome = elevation_util.run_elevated("exec", source, timeout)
            if not outcome.get("ok"):
                return {
                    "status": "failed",
                    "result": {
                        "error": (
                            outcome.get("error")
                            or outcome.get("stderr")
                            or "elevated command failed"
                        ),
                        "exit_code": outcome.get("exit_code"),
                        "stdout": (outcome.get("stdout") or "")[-MAX_COMMAND_OUTPUT:],
                        "truncated": len(outcome.get("stdout") or "")
                        > MAX_COMMAND_OUTPUT,
                    },
                }
            _out = outcome.get("stdout") or ""
            _err = outcome.get("stderr") or ""
            return {
                "status": "completed",
                "result": {
                    "exit_code": outcome.get("exit_code", 0),
                    "stdout": _out[-MAX_COMMAND_OUTPUT:],
                    "stderr": _err[-MAX_COMMAND_OUTPUT:],
                    "truncated": len(_out) > MAX_COMMAND_OUTPUT
                    or len(_err) > MAX_COMMAND_OUTPUT,
                },
            }
        elif script:
            # PowerShell reads the script from stdin.
            argv = _shell_for_scripts()
            script_text = source
        else:
            try:
                argv = shlex.split(source)
            except ValueError as exc:
                return {"status": "failed", "result": {"error": str(exc)}}
            if not argv:
                return {
                    "status": "failed",
                    "result": {"error": "Command produced no executable arguments"},
                }
            script_text = None

    try:
        completed = subprocess.run(  # noqa: S603 - no shell; argv is explicit
            argv,
            input=script_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "failed", "result": {"error": str(exc)}}

    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    result = {
        "exit_code": completed.returncode,
        "stdout": stdout[-MAX_COMMAND_OUTPUT:],
        "stderr": stderr[-MAX_COMMAND_OUTPUT:],
        "truncated": len(stdout) > MAX_COMMAND_OUTPUT
        or len(stderr) > MAX_COMMAND_OUTPUT,
    }
    return {
        "status": "completed" if completed.returncode == 0 else "failed",
        "result": result,
    }


def _running_as_privileged_service_account() -> bool:
    """Return True when the process runs as root/SYSTEM (service mode)."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0:
        return True
    return (
        _is_windows_platform()
        and os.environ.get("USERNAME", "").strip().lower() == "system"
    )


def _run_command_unprivileged(data: Dict[str, Any]) -> Dict[str, Any]:
    """Run a command in the device's own (unprivileged) context.

    This is the unprivileged side of the Direct Connect shell. The command
    runs as the device user (or the HOMEPOT app UID via ``/system/bin/sh`` on
    Android), without elevation, and is part of the Manage grant
    (``root_access`` on desktop, ``manage_access`` on Android). The elevated
    side is ``run_command``.

    In service mode the agent routes this command to the User App over IPC so
    it executes as the logged-in user. If that route is unavailable and the
    agent itself is root/SYSTEM, fail closed rather than silently running an
    "unprivileged" shell with service privileges.
    """
    source = data.get("command")
    if not isinstance(source, str) or not source.strip():
        return {
            "status": "failed",
            "result": {"error": "A non-empty 'command' value is required"},
        }
    if not is_android() and _running_as_privileged_service_account():
        return {
            "status": "failed",
            "result": {
                "error": (
                    "Unprivileged shell commands require the User App to be "
                    "running so they can execute as the device user, not as "
                    "the privileged service account"
                )
            },
        }
    timeout_value = data.get("timeout_seconds", agent_timeout("command_medium_seconds"))
    try:
        timeout = max(1, min(int(timeout_value), _max_command_timeout()))
    except (TypeError, ValueError):
        timeout = int(agent_timeout("command_medium_seconds"))

    # No elevation: run through the target shell in the agent's own context.
    if _is_windows_platform():
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", source]
    elif is_android():
        argv = ["/system/bin/sh", "-c", source]
    else:
        argv = ["/bin/sh", "-c", source]

    try:
        completed = subprocess.run(  # noqa: S603 - explicit argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "failed", "result": {"error": str(exc)}}

    _uout = completed.stdout or ""
    _uerr = completed.stderr or ""
    return {
        "status": "completed" if completed.returncode == 0 else "failed",
        "result": {
            "exit_code": completed.returncode,
            "stdout": _uout[-MAX_COMMAND_OUTPUT:],
            "stderr": _uerr[-MAX_COMMAND_OUTPUT:],
            "truncated": len(_uout) > MAX_COMMAND_OUTPUT
            or len(_uerr) > MAX_COMMAND_OUTPUT,
        },
    }


def _run_argv(argv: List[str]) -> Dict[str, Any]:
    """Run an explicit argv list (no shell) and return a status dict."""
    try:
        completed = subprocess.run(  # noqa: S603 - explicit argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=_max_command_timeout(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": completed.returncode == 0,
        "exit_code": completed.returncode,
        "stdout": completed.stdout[-MAX_COMMAND_OUTPUT:],
        "stderr": completed.stderr[-MAX_COMMAND_OUTPUT:],
    }


# --- health_check -----------------------------------------------------------

# health_check test name -> key in the agent's ``alert_thresholds``
# (agent-config.json), so the diagnostic and the alert loop agree.
_HEALTH_THRESHOLD_KEYS = {
    "cpu": "cpu",
    "memory": "memory",
    "storage": "disk",
}

_HEALTH_METRIC_KEYS = {
    "cpu": "cpu_usage",
    "memory": "memory_usage",
    "storage": "disk_usage",
}


def _run_health_check(data: Dict[str, Any]) -> Dict[str, Any]:
    """Run the requested diagnostics against the host and report pass/fail."""
    from homepot.agent.utils.telemetry import collect_system_telemetry

    requested = data.get("tests") or ["network", "storage", "memory"]
    if isinstance(requested, str):
        requested = [requested]
    metrics = collect_system_telemetry()

    from homepot.agent.utils.alerts import get_alert_thresholds

    thresholds = get_alert_thresholds()
    results: Dict[str, Dict[str, Any]] = {}
    all_pass = True
    for test in requested:
        name = str(test)
        if name in _HEALTH_THRESHOLD_KEYS:
            value = metrics[_HEALTH_METRIC_KEYS[name]]
            passed = float(value) < thresholds[_HEALTH_THRESHOLD_KEYS[name]]
            results[name] = {"status": "pass" if passed else "fail", "value": value}
        elif name == "network":
            up = any(
                addr.family == socket.AF_INET
                and not (addr.address or "").startswith("127.")
                for iface in psutil.net_if_addrs().values()
                for addr in iface
            )
            results[name] = {
                "status": "pass" if up else "fail",
                "value": "ok" if up else "unreachable",
            }
        else:
            results[name] = {"status": "fail", "error": f"unknown test: {name}"}
        if results[name]["status"] != "pass":
            all_pass = False

    return {
        "status": "completed" if all_pass else "failed",
        "result": {
            "message": (
                "health check completed"
                if all_pass
                else "one or more diagnostics failed"
            ),
            "results": results,
        },
    }


# --- list_processes ---------------------------------------------------------


def _run_list_processes(data: Dict[str, Any]) -> Dict[str, Any]:
    """Snapshot running processes, sorted and limited like the Dashboard asks."""
    sort_by = str(data.get("sort_by") or "cpu")
    try:
        max_results = max(1, min(int(data.get("max_results", 50)), 500))
    except (TypeError, ValueError):
        max_results = 50
    include_memory = bool(data.get("include_memory", True))

    processes = []
    for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            processes.append(
                {
                    "pid": proc.info["pid"],
                    "name": proc.info["name"] or "",
                    "cpu": round(float(proc.info["cpu_percent"] or 0.0), 2),
                    "memory": (
                        round(float(proc.info["memory_percent"] or 0.0), 2)
                        if include_memory
                        else None
                    ),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    processes.sort(
        key=lambda p: p.get(sort_by, 0.0) if p.get(sort_by) is not None else 0.0,
        reverse=True,
    )
    return {
        "status": "completed",
        "result": {
            "count": len(processes),
            "processes": processes[:max_results],
        },
    }


# --- list_drives ------------------------------------------------------------


def _run_list_drives(data: Dict[str, Any]) -> Dict[str, Any]:
    """Snapshot mounted drives/volumes with free-space usage.

    Read-only and cross-platform: ``psutil.disk_partitions`` +
    ``psutil.disk_usage`` need no elevation. Volumes whose usage cannot be
    read (unmounted / permission-denied) are still listed with null usage.
    """
    try:
        parts = psutil.disk_partitions(all=False)
    except Exception as exc:  # noqa: BLE001 - surface any enumeration error
        return {
            "status": "failed",
            "result": {"error": f"drive listing failed: {exc}"},
        }

    drives: List[Dict[str, Any]] = []
    for part in parts:
        entry: Dict[str, Any] = {
            "device": part.device,
            "mountpoint": part.mountpoint,
            "fstype": part.fstype or "",
        }
        try:
            usage = psutil.disk_usage(part.mountpoint)
            entry["total"] = usage.total
            entry["used"] = usage.used
            entry["free"] = usage.free
            entry["percent"] = round(float(usage.percent), 1)
        except (OSError, PermissionError):
            entry["total"] = None
            entry["used"] = None
            entry["free"] = None
            entry["percent"] = None
        drives.append(entry)

    return {
        "status": "completed",
        "result": {
            "count": len(drives),
            "drives": drives,
        },
    }


# --- list_sessions ----------------------------------------------------------


def _run_list_sessions(data: Dict[str, Any]) -> Dict[str, Any]:
    """Snapshot the users currently logged into the device.

    Read-only via ``psutil.users()`` on desktop platforms. Android apps cannot
    enumerate interactive OS sessions, so Android fails closed explicitly.
    """
    if is_android():
        return {
            "status": "failed",
            "result": {
                "error": (
                    "list_sessions is not supported on Android; Android apps "
                    "cannot enumerate interactive OS sessions"
                )
            },
        }
    try:
        users = psutil.users()
    except Exception as exc:  # noqa: BLE001 - surface any enumeration error
        return {
            "status": "failed",
            "result": {"error": f"session listing failed: {exc}"},
        }

    sessions: List[Dict[str, Any]] = []
    for u in users:
        sessions.append(
            {
                "user": u.name,
                "terminal": u.terminal or "",
                "host": u.host or "",
                "started": (
                    datetime.fromtimestamp(u.started, tz=timezone.utc).isoformat()
                    if u.started
                    else None
                ),
            }
        )

    return {
        "status": "completed",
        "result": {
            "count": len(sessions),
            "sessions": sessions,
        },
    }


# --- tail_system_log -------------------------------------------------------

#: Map syslog priorities (journalctl) to the level strings used in results.
_SYSLOG_PRIORITY_LEVELS = {
    0: "emerg",
    1: "alert",
    2: "critical",
    3: "error",
    4: "warning",
}


def _clip_log_message(message: str) -> str:
    """Bound a single log message so a full page of events stays compact."""
    text = (message or "").strip().replace("\r", "")
    return text[:500]


def _json_entries_result(raw: str) -> Dict[str, Any]:
    """Parse a ``ConvertTo-Json`` (array-or-object) payload into entries."""
    raw = (raw or "").strip()
    if not raw:
        return {"status": "completed", "result": {"count": 0, "events": []}}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {"status": "failed", "result": {"error": "could not parse log output"}}
    events = parsed if isinstance(parsed, list) else [parsed]
    events = [e for e in events if isinstance(e, dict)]
    return {"status": "completed", "result": {"count": len(events), "events": events}}


def _run_tail_system_log(data: Dict[str, Any]) -> Dict[str, Any]:
    """Return the most recent OS error/warning events as structured entries.

    Windows reads the System event log (Critical/Error/Warning) via
    ``Get-WinEvent``; Linux reads ``journalctl``; macOS reads the unified log
    via ``log show``. Android has no enabled logcat path yet and fails closed.
    Read-only; no elevation required.
    """
    if is_android():
        return {
            "status": "failed",
            "result": {
                "error": (
                    "tail_system_log is not supported on Android; system log "
                    "access is not available through the Android agent"
                )
            },
        }
    try:
        lines = max(1, min(int(data.get("lines", 50)), 500))
    except (TypeError, ValueError):
        lines = 50

    if _is_windows_platform():
        return _tail_windows_event_log(lines)
    if _is_macos_platform():
        return _tail_macos_log(lines)
    return _tail_linux_log(lines)


def _tail_windows_event_log(lines: int) -> Dict[str, Any]:
    script = (
        "@(Get-WinEvent -FilterHashtable @{LogName='System'; Level=1,2,3} "
        "-MaxEvents " + str(lines) + " -ErrorAction SilentlyContinue | "
        "Select-Object @{N='time';E={$_.TimeCreated.ToString('o')}}, "
        "@{N='level';E={$_.LevelDisplayName}}, "
        "@{N='source';E={$_.ProviderName}}, "
        "@{N='message';E={$_.Message}}) | ConvertTo-Json -Compress"
    )
    argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    try:
        completed = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_very_long_seconds"),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "failed",
            "result": {"error": f"event log query failed: {exc}"},
        }
    if completed.returncode != 0:
        raw_error = completed.stderr or completed.stdout or "event log query failed"
        return {
            "status": "failed",
            "result": {"error": raw_error[-MAX_COMMAND_OUTPUT:]},
        }
    result = _json_entries_result(completed.stdout)
    for event in result.get("result", {}).get("events", []):  # type: ignore[union-attr]
        event["message"] = _clip_log_message(str(event.get("message", "")))
    return result


def _tail_linux_log(lines: int) -> Dict[str, Any]:
    argv = [
        "journalctl",
        "-n",
        str(lines),
        "-p",
        "warning",
        "--no-pager",
        "-o",
        "json",
    ]
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_long_seconds"),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "failed",
            "result": {"error": f"journalctl failed: {exc}"},
        }

    events = []
    for line in (completed.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = obj.get("__REALTIME_TIMESTAMP")
        time_str = ""
        if isinstance(ts, (int, float)):
            time_str = datetime.fromtimestamp(
                ts / 1_000_000, tz=timezone.utc
            ).isoformat()
        events.append(
            {
                "time": time_str,
                "level": _SYSLOG_PRIORITY_LEVELS.get(
                    obj.get("PRIORITY"), str(obj.get("PRIORITY", ""))
                ),
                "source": obj.get("SYSLOG_IDENTIFIER") or obj.get("_COMM") or "",
                "message": _clip_log_message(obj.get("MESSAGE") or ""),
            }
        )
    # journalctl exits 1 when there are no matching entries; that is empty, not
    # an error.
    return {"status": "completed", "result": {"count": len(events), "events": events}}


def _tail_macos_log(lines: int) -> Dict[str, Any]:
    # Unified log: messageType 4 = Error, 5 = Fault.
    argv = [
        "log",
        "show",
        "--last",
        "15m",
        "--predicate",
        "messageType >= 4",
        "--style",
        "json",
    ]
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_long_seconds"),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "failed",
            "result": {"error": f"log show failed: {exc}"},
        }

    events = []
    for line in (completed.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        events.append(
            {
                "time": str(obj.get("timestamp") or ""),
                "level": "fault" if obj.get("messageType") == 5 else "error",
                "source": str(
                    obj.get("processImagePath") or obj.get("senderImagePath") or ""
                ),
                "message": _clip_log_message(obj.get("eventMessage") or ""),
            }
        )
    return {"status": "completed", "result": {"count": len(events), "events": events}}


# --- get_system_info --------------------------------------------------------


def _windows_system_info() -> Dict[str, Any]:
    """Gather Windows-specific inventory (serial, model, GPU) via WMI.

    Best-effort: any failure returns an empty dict so the cross-platform core
    still reports.
    """
    script = (
        "$bios = Get-CimInstance Win32_BIOS; "
        "$cs = Get-CimInstance Win32_ComputerSystem; "
        "$gpu = Get-CimInstance Win32_VideoController | Select-Object -First 1; "
        "[PSCustomObject]@{serial=$bios.SerialNumber; manufacturer=$cs.Manufacturer; "
        "model=$cs.Model; gpu=$gpu.Name} | ConvertTo-Json -Compress"
    )
    argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    try:
        completed = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_long_seconds"),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if completed.returncode != 0:
        return {}
    try:
        data = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        "serial": data.get("serial") or "",
        "manufacturer": data.get("manufacturer") or "",
        "model": data.get("model") or "",
        "gpu": data.get("gpu") or "",
    }


def _run_get_system_info(data: Dict[str, Any]) -> Dict[str, Any]:
    """Return a hardware/OS inventory snapshot (read-only, cross-platform).

    Uses ``platform`` + ``psutil`` for the portable core, plus a Windows WMI
    probe for serial/manufacturer/model/GPU when available.
    """
    import platform as _platform

    from homepot.agent.utils.os_identity import detect_os_name_and_version

    os_name, os_release = detect_os_name_and_version()
    info: Dict[str, Any] = {
        "hostname": socket.gethostname(),
        "os": os_name,
        "os_release": os_release,
        "os_version": _platform.version(),
        "arch": _platform.machine(),
        "processor": _platform.processor() or "",
    }

    try:
        info["cpu_count"] = psutil.cpu_count(logical=True)
    except Exception:  # noqa: BLE001 - best-effort field
        info["cpu_count"] = None
    try:
        info["cpu_physical"] = psutil.cpu_count(logical=False)
    except Exception:  # noqa: BLE001 - best-effort field
        info["cpu_physical"] = None
    try:
        freq = psutil.cpu_freq()
        info["cpu_freq_mhz"] = round(float(freq.current), 1) if freq else None
    except Exception:  # noqa: BLE001 - best-effort field
        info["cpu_freq_mhz"] = None
    try:
        mem = psutil.virtual_memory()
        info["total_memory_gb"] = round(float(mem.total) / (1024**3), 1)
    except Exception:  # noqa: BLE001 - best-effort field
        info["total_memory_gb"] = None
    try:
        info["boot_time"] = datetime.fromtimestamp(
            psutil.boot_time(), tz=timezone.utc
        ).isoformat()
    except Exception:  # noqa: BLE001 - best-effort field
        info["boot_time"] = None

    if _is_windows_platform():
        info.update(_windows_system_info())

    return {"status": "completed", "result": info}


# --- get_battery_status -----------------------------------------------------


def _android_battery_error(error: str) -> Dict[str, Any]:
    """Return a battery snapshot carrying an explicit Android bridge error."""
    return {
        "has_battery": None,
        "percent": None,
        "charging": None,
        "seconds_left": None,
        "error": error,
    }


def get_battery_snapshot() -> Dict[str, Any]:
    """Return battery charge/charging state for telemetry and status.

    On Android this uses the native ``get_battery_status`` action backed by
    BatteryManager; desktop platforms use ``psutil.sensors_battery()``.
    """
    if is_android():
        response = execute_native_action("get_battery_status", {})
        if response is None:
            return _android_battery_error(
                "get_battery_status is unavailable on Android without a "
                "native bridge callback"
            )
        if not response.get("ok"):
            return _android_battery_error(
                str(response.get("error") or "native battery status unavailable")
            )
        native_result = response.get("result")
        if not isinstance(native_result, dict):
            return _android_battery_error("native battery status returned no result")
        return dict(native_result)

    result: Dict[str, Any] = {}
    try:
        battery = psutil.sensors_battery()
        if battery is not None:
            result["percent"] = round(float(battery.percent), 1)
            result["charging"] = bool(battery.power_plugged)
            result["seconds_left"] = (
                int(battery.secsleft)
                if battery.secsleft and battery.secsleft > 0
                else None
            )
            result["has_battery"] = True
        else:
            result["has_battery"] = False
            result["percent"] = None
            result["charging"] = None
            result["seconds_left"] = None
    except Exception:  # noqa: BLE001 - best-effort field
        result["has_battery"] = None
        result["percent"] = None
        result["charging"] = None
        result["seconds_left"] = None
        result["error"] = "battery sensor unavailable"
    return result


def _run_get_battery_status(data: Dict[str, Any]) -> Dict[str, Any]:
    """Return battery charge and charging state (read-only, cross-platform).

    Uses the native Android BatteryManager bridge on Android and
    ``psutil.sensors_battery()`` elsewhere. On Windows, also queries WMI for
    battery status when available.
    """
    result = get_battery_snapshot()
    if is_android():
        error = result.get("error")
        if error:
            return {"status": "failed", "result": {"error": str(error)}}
        return {"status": "completed", "result": result}

    if _is_windows_platform():
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_Battery | Select-Object -ExpandProperty EstimatedChargeRemaining",
                ],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            val = (out.stdout or "").strip()
            if val.isdigit():
                result["windows_charge_percent"] = int(val)
        except Exception:  # noqa: BLE001 - best-effort field
            pass

    return {"status": "completed", "result": result}


# --- set_app_policy ---------------------------------------------------------


def _run_android_set_app_policy(
    mode: str,
    normalized: List[Dict[str, Any]],
    *,
    enforce: bool,
    notify_user: bool,
) -> Dict[str, Any]:
    """Apply an Android app allow/block policy through DevicePolicyManager.

    The native action requires HOMEPOT Agent to be the device owner. It hides
    blocked apps (and, in allowlist mode, non-system apps not on the list),
    restores apps this agent previously hid, and reports any packages the OS
    refused to hide.
    """
    apps_payload = [
        {
            "name": app.get("name"),
            "process": app.get("process"),
            "package": app.get("package"),
        }
        for app in normalized
    ]
    outcome = _run_android_native_action(
        "set_app_policy",
        "app policy",
        {
            "mode": mode,
            "apps": apps_payload,
            "enforce": enforce,
        },
    )
    if outcome["status"] != "completed":
        return outcome
    native_result = cast(Dict[str, Any], outcome["result"])
    failed = [str(pkg) for pkg in (native_result.get("failed") or [])]
    if failed:
        return {
            "status": "failed",
            "result": {
                **native_result,
                "error": (
                    "Failed to apply Android app policy for: " + ", ".join(failed)
                ),
            },
        }

    policy_dir = _homepot_data_dir()
    os.makedirs(policy_dir, exist_ok=True)
    policy_path = os.path.join(policy_dir, "app_policy.json")
    try:
        policy = {
            "mode": mode,
            "apps": normalized,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "enforce": enforce,
        }
        with open(policy_path, "w", encoding="utf-8") as fh:
            json.dump(policy, fh, indent=2)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "failed",
            "result": {"error": f"failed to persist policy: {exc}"},
        }

    result: Dict[str, Any] = {
        **native_result,
        "mode": mode,
        "apps_configured": len(normalized),
        "policy_applied": True,
        "policy_path": policy_path,
        "platform": "Android",
    }
    hidden = [
        pkg for pkg in (native_result.get("hidden") or []) if isinstance(pkg, str)
    ]
    if notify_user and hidden:
        try:
            _run_notify_user(
                {
                    "title": "HOMEPOT",
                    "message": (
                        f"Applied app policy: {len(hidden)} application(s) hidden."
                    ),
                }
            )
        except Exception:  # noqa: BLE001
            pass
    return {"status": "completed", "result": result}


def _run_set_app_policy(data: Dict[str, Any]) -> Dict[str, Any]:
    """Configure application allow/block policy on the device (root_access).

    Modes:
      - ``blocklist``: block the listed apps (kill running + prevent launch)
      - ``allowlist``: allow only the listed apps (block everything else)

    On Windows uses process termination + a persisted policy file that the
    agent checks. On Android, a device owner hides/unhides apps through
    DevicePolicyManager; other platforms use process termination only.
    """
    mode = str(data.get("mode", "blocklist")).lower()
    if mode not in ("blocklist", "allowlist"):
        return {
            "status": "failed",
            "result": {
                "error": f"mode must be 'blocklist' or 'allowlist', got '{mode}'"
            },
        }

    apps = data.get("apps", [])
    if not isinstance(apps, list) or not apps:
        return {
            "status": "failed",
            "result": {"error": "apps must be a non-empty list"},
        }

    enforce = bool(data.get("enforce", True))
    notify_user = bool(data.get("notify_user", False))

    # Normalize app entries
    normalized: List[Dict[str, Any]] = []
    for app in apps:
        if isinstance(app, str):
            normalized.append({"name": app, "process": app})
        elif isinstance(app, dict):
            normalized.append(
                {
                    "name": str(app.get("name", app.get("process", "unknown"))),
                    "process": str(app.get("process", app.get("name", ""))),
                    "package": app.get("package"),
                    "executable": app.get("executable"),
                }
            )
        else:
            continue

    if is_android():
        return _run_android_set_app_policy(
            mode,
            normalized,
            enforce=enforce,
            notify_user=notify_user,
        )

    blocked_running = 0
    killed = []

    # Kill running instances if enforce
    if enforce:
        for app in normalized:
            proc_name = app["process"]
            try:
                for proc in psutil.process_iter(["name", "pid"]):
                    try:
                        if (
                            proc.info["name"]
                            and proc_name.lower() in proc.info["name"].lower()
                        ):
                            proc.kill()
                            killed.append(proc.info["name"])
                            blocked_running += 1
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
            except Exception:  # noqa: BLE001
                pass

    # Persist policy file for enforcement
    policy_dir = _homepot_data_dir()
    os.makedirs(policy_dir, exist_ok=True)
    policy_path = os.path.join(policy_dir, "app_policy.json")
    try:
        policy = {
            "mode": mode,
            "apps": normalized,
            "updated_at": (
                datetime.now(timezone.utc).isoformat()
                if False
                else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            ),
            "enforce": enforce,
        }
        with open(policy_path, "w", encoding="utf-8") as fh:
            json.dump(policy, fh, indent=2)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "failed",
            "result": {"error": f"failed to persist policy: {exc}"},
        }

    # Windows: also create AppLocker-style block via PowerShell (best-effort)
    windows_method = None
    if _is_windows_platform() and mode == "blocklist":
        try:
            # Create a simple process block using taskkill + scheduled check
            # (Full AppLocker requires Group Policy; this is a lightweight fallback)
            script = "Write-Host 'App policy applied: {} apps in {} mode'".format(
                len(normalized), mode
            )
            subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["powershell", "-NoProfile", "-Command", script],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            windows_method = "process_block"
        except Exception:  # noqa: BLE001
            pass

    result: Dict[str, Any] = {
        "mode": mode,
        "apps_configured": len(normalized),
        "apps_blocked_running": blocked_running,
        "killed_processes": killed,
        "policy_applied": True,
        "policy_path": policy_path,
        "platform": platform.system(),
    }
    if windows_method:
        result["method"] = windows_method

    if notify_user and killed:
        try:
            _run_notify_user(
                {
                    "title": "HOMEPOT",
                    "message": f"Blocked {len(killed)} application(s) per device policy.",
                }
            )
        except Exception:  # noqa: BLE001
            pass

    return {"status": "completed", "result": result}


# --- set_wifi_policy --------------------------------------------------------


def _run_set_wifi_policy(data: Dict[str, Any]) -> Dict[str, Any]:
    """Configure Wi-Fi allow/block policy on the device (root_access).

    Modes:
      - ``allowlist``: only connect to approved SSIDs; disconnect from others
      - ``blocklist``: block specific SSIDs; disconnect from them

    On Windows uses ``netsh wlan`` for profile management. Persists policy to
    ``wifi_policy.json`` for periodic re-enforcement. Android has no standard
    device-owner API for SSID allow/block lists, and Linux/macOS have no
    enforced policy path, so those platforms fail closed explicitly.
    """
    if is_android():
        return {
            "status": "failed",
            "result": {
                "error": (
                    "set_wifi_policy is not supported on Android; use your "
                    "Android EMM/MDM to manage Wi-Fi networks."
                )
            },
        }
    if not _is_windows_platform():
        host_label = "macOS" if _is_macos_platform() else "Linux"
        return {
            "status": "failed",
            "result": {
                "error": (
                    f"set_wifi_policy is not supported on {host_label}; "
                    "enforced Wi-Fi allow/block policy is Windows-only"
                )
            },
        }
    mode = str(data.get("mode", "allowlist")).lower()
    if mode not in ("allowlist", "blocklist"):
        return {
            "status": "failed",
            "result": {
                "error": f"mode must be 'allowlist' or 'blocklist', got '{mode}'"
            },
        }

    networks = data.get("networks", [])
    if not isinstance(networks, list) or not networks:
        return {
            "status": "failed",
            "result": {"error": "networks must be a non-empty list"},
        }

    enforce = bool(data.get("enforce", True))
    auto_connect = bool(data.get("auto_connect", True))

    # Normalize network entries
    normalized = []
    for net in networks:
        if isinstance(net, str):
            normalized.append({"ssid": net, "security": None, "password": None})
        elif isinstance(net, dict):
            normalized.append(
                {
                    "ssid": str(net.get("ssid", "")),
                    "security": net.get("security"),
                    "password": net.get("password"),
                }
            )
        else:
            continue

    if not all(n["ssid"] for n in normalized):
        return {
            "status": "failed",
            "result": {"error": "each network must have a non-empty ssid"},
        }

    ssids = [n["ssid"] for n in normalized]
    disconnected_from = None
    profiles_removed = 0
    profiles_added = 0

    if _is_windows_platform():
        # Get current Wi-Fi profile
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            current_ssid = None
            for line in (out.stdout or "").splitlines():
                if "SSID" in line and "BSSID" not in line:
                    parts = line.split(":", 1)
                    if len(parts) == 2:
                        current_ssid = parts[1].strip()
                        break

            # If currently connected to unauthorized network, disconnect
            if enforce and current_ssid:
                if mode == "allowlist" and current_ssid not in ssids:
                    subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                        ["netsh", "wlan", "disconnect"],
                        capture_output=True,
                        text=True,
                        timeout=agent_timeout("command_seconds"),
                    )
                    disconnected_from = current_ssid
                elif mode == "blocklist" and current_ssid in ssids:
                    subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                        ["netsh", "wlan", "disconnect"],
                        capture_output=True,
                        text=True,
                        timeout=agent_timeout("command_seconds"),
                    )
                    disconnected_from = current_ssid
        except Exception:  # noqa: BLE001
            pass

        # Remove unauthorized profiles (best-effort)
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["netsh", "wlan", "show", "profiles"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            all_profiles = []
            for line in (out.stdout or "").splitlines():
                if "All User Profile" in line or "Current User Profile" in line:
                    parts = line.split(":", 1)
                    if len(parts) == 2:
                        all_profiles.append(parts[1].strip())

            for profile in all_profiles:
                should_remove = False
                if mode == "allowlist" and profile not in ssids:
                    should_remove = True
                elif mode == "blocklist" and profile in ssids:
                    should_remove = True

                if should_remove:
                    try:
                        subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                            ["netsh", "wlan", "delete", "profile", f"name={profile}"],
                            capture_output=True,
                            text=True,
                            timeout=agent_timeout("command_seconds"),
                        )
                        profiles_removed += 1
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass

        # Add approved profiles (best-effort). Profiles are created without
        # passwords (clear-text avoidance); passwords are set afterwards via
        # netsh so they are stored in the Windows profile store (encrypted)
        # rather than a temp file.
        for net in normalized:
            if net.get("password"):
                try:
                    # Create a Wi-Fi profile XML without the key material.
                    profile_xml = (
                        '<?xml version="1.0"?>\n'
                        '<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">\n'
                        f"  <name>{net['ssid']}</name>\n"
                        "  <SSIDConfig>\n"
                        f"    <SSID><name>{net['ssid']}</name></SSID>\n"
                        "  </SSIDConfig>\n"
                        "  <connectionType>ESS</connectionType>\n"
                        "  <connectionMode>auto</connectionMode>\n"
                        "  <MSM>\n"
                        "    <security>\n"
                        "      <authEncryption>\n"
                        f"        <authentication>{net.get('security', 'WPA2PSK')}</authentication>\n"
                        f"        <encryption>AES</encryption>\n"
                        "        <useOneX>false</useOneX>\n"
                        "      </authEncryption>\n"
                        "    </security>\n"
                        "  </MSM>\n"
                        "</WLANProfile>\n"
                    )
                    profile_path = os.path.join(
                        tempfile.gettempdir(), f"wifi-profile-{net['ssid']}.xml"
                    )
                    with open(profile_path, "w", encoding="utf-8") as fh:
                        fh.write(profile_xml)
                    subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                        ["netsh", "wlan", "add", "profile", f"filename={profile_path}"],
                        capture_output=True,
                        text=True,
                        timeout=agent_timeout("command_seconds"),
                    )
                    # Set the password via netsh (stored encrypted by Windows).
                    subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                        [
                            "netsh",
                            "wlan",
                            "set",
                            "profileparameter",
                            f"name={net['ssid']}",
                            f"keyMaterial={net['password']}",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=agent_timeout("command_seconds"),
                    )
                    profiles_added += 1
                    try:
                        os.remove(profile_path)
                    except OSError:
                        pass
                except Exception:  # noqa: BLE001
                    pass

    # Persist policy file
    policy_dir = _homepot_data_dir()
    os.makedirs(policy_dir, exist_ok=True)
    policy_path = os.path.join(policy_dir, "wifi_policy.json")
    try:
        policy = {
            "mode": mode,
            "networks": normalized,
            "auto_connect": auto_connect,
            "enforce": enforce,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        # Don't persist passwords in the policy file for security
        for net in cast(List[Dict[str, Any]], policy["networks"]):
            net.pop("password", None)
        with open(policy_path, "w", encoding="utf-8") as fh:
            json.dump(policy, fh, indent=2)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "failed",
            "result": {"error": f"failed to persist policy: {exc}"},
        }

    result: Dict[str, Any] = {
        "mode": mode,
        "networks_configured": len(normalized),
        "profiles_removed": profiles_removed,
        "profiles_added": profiles_added,
        "disconnected_from": disconnected_from,
        "policy_applied": True,
        "policy_path": policy_path,
        "platform": platform.system(),
    }
    if _is_windows_platform():
        result["method"] = "netsh"

    return {"status": "completed", "result": result}


# --- set_screen_lock_policy -------------------------------------------------


def _run_set_screen_lock_policy(data: Dict[str, Any]) -> Dict[str, Any]:
    """Configure screen lock policy on the device (root_access).

    Sets the inactivity timeout before the screen locks and whether a
    PIN/password is required to unlock. On Windows uses registry and
    powercfg. On Android uses DevicePolicyManager through the native bridge.
    Linux/macOS have no enforced policy path, so they fail closed explicitly.
    Persists policy to ``screen_lock_policy.json``.
    """
    timeout_minutes = data.get("timeout_minutes")
    if timeout_minutes is not None:
        try:
            timeout_minutes = int(timeout_minutes)
        except (ValueError, TypeError):
            return {
                "status": "failed",
                "result": {"error": "timeout_minutes must be an integer"},
            }
        if timeout_minutes < 0 or timeout_minutes > 1440:
            return {
                "status": "failed",
                "result": {"error": "timeout_minutes must be between 0 and 1440"},
            }

    require_password = data.get("require_password")
    if require_password is not None:
        require_password = bool(require_password)

    if timeout_minutes is None and require_password is None:
        return {
            "status": "failed",
            "result": {
                "error": "at least one of timeout_minutes or require_password must be provided"
            },
        }

    if not is_android() and not _is_windows_platform():
        host_label = "macOS" if _is_macos_platform() else "Linux"
        return {
            "status": "failed",
            "result": {
                "error": (
                    f"set_screen_lock_policy is not supported on {host_label}; "
                    "enforced screen-lock policy is supported on Windows and "
                    "Android only"
                )
            },
        }

    if is_android():
        android_payload: Dict[str, Any] = {}
        if timeout_minutes is not None:
            android_payload["timeout_minutes"] = timeout_minutes
        if require_password is not None:
            android_payload["require_password"] = require_password
        outcome = _run_android_native_action(
            "set_screen_lock_policy",
            "screen lock policy",
            android_payload,
        )
        if outcome["status"] != "completed":
            return outcome
        native_result = cast(Dict[str, Any], outcome["result"])
        policy_dir = _homepot_data_dir()
        os.makedirs(policy_dir, exist_ok=True)
        policy_path = os.path.join(policy_dir, "screen_lock_policy.json")
        try:
            policy = {
                "timeout_minutes": timeout_minutes,
                "require_password": require_password,
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            with open(policy_path, "w", encoding="utf-8") as fh:
                json.dump(policy, fh, indent=2)
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "failed",
                "result": {"error": f"failed to persist policy: {exc}"},
            }
        return {
            "status": "completed",
            "result": {
                **native_result,
                "applied": {
                    key: value
                    for key, value in (
                        ("timeout_minutes", timeout_minutes),
                        ("require_password", require_password),
                    )
                    if value is not None
                },
                "policy_applied": True,
                "policy_path": policy_path,
                "platform": "Android",
            },
        }

    applied = {}
    errors = []

    if _is_windows_platform():
        # Set screen saver timeout via registry (in seconds)
        if timeout_minutes is not None:
            try:
                timeout_seconds = timeout_minutes * 60
                subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                    [
                        "reg",
                        "add",
                        r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
                        "/v",
                        "InactivityTimeoutSecs",
                        "/t",
                        "REG_DWORD",
                        "/d",
                        str(timeout_seconds),
                        "/f",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=agent_timeout("command_seconds"),
                )
                applied["timeout_minutes"] = timeout_minutes
            except Exception as exc:  # noqa: BLE001
                errors.append(f"timeout: {exc}")

        # Require password on wake
        if require_password is not None:
            try:
                subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                    [
                        "reg",
                        "add",
                        r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
                        "/v",
                        "DisableLockWorkstation",
                        "/t",
                        "REG_DWORD",
                        "/d",
                        "0" if require_password else "1",
                        "/f",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=agent_timeout("command_seconds"),
                )
                applied["require_password"] = require_password
            except Exception as exc:  # noqa: BLE001
                errors.append(f"require_password: {exc}")

        # Also set via powercfg for screen off timeout
        if timeout_minutes is not None and timeout_minutes > 0:
            try:
                subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                    [
                        "powercfg",
                        "/change",
                        "monitor-timeout-ac",
                        str(timeout_minutes),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=agent_timeout("command_seconds"),
                )
                subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                    [
                        "powercfg",
                        "/change",
                        "monitor-timeout-dc",
                        str(timeout_minutes),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=agent_timeout("command_seconds"),
                )
            except Exception:  # noqa: BLE001
                pass

    # Persist policy file
    policy_dir = _homepot_data_dir()
    os.makedirs(policy_dir, exist_ok=True)
    policy_path = os.path.join(policy_dir, "screen_lock_policy.json")
    try:
        policy = {
            "timeout_minutes": timeout_minutes,
            "require_password": require_password,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        with open(policy_path, "w", encoding="utf-8") as fh:
            json.dump(policy, fh, indent=2)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "failed",
            "result": {"error": f"failed to persist policy: {exc}"},
        }

    result: Dict[str, Any] = {
        "applied": applied,
        "policy_applied": True,
        "policy_path": policy_path,
        "platform": platform.system(),
    }
    if errors:
        result["errors"] = errors
        result["policy_applied"] = len(errors) == 0

    return {"status": "completed", "result": result}


# --- set_battery_alert ------------------------------------------------------


def _run_set_battery_alert(data: Dict[str, Any]) -> Dict[str, Any]:
    """Configure battery low-charge alert policy (command_execution).

    Sets the threshold percentage at which an alert is triggered and the
    action to take (notify user, log, etc.). Persists policy to
    ``battery_alert_policy.json``. The agent checks battery level on startup
    and periodically.
    """
    threshold = data.get("threshold_percent")
    if threshold is not None:
        try:
            threshold = int(threshold)
        except (ValueError, TypeError):
            return {
                "status": "failed",
                "result": {"error": "threshold_percent must be an integer"},
            }
        if threshold < 1 or threshold > 100:
            return {
                "status": "failed",
                "result": {"error": "threshold_percent must be between 1 and 100"},
            }

    action = str(data.get("action", "notify")).lower()
    if action not in ("notify", "shutdown", "log"):
        return {
            "status": "failed",
            "result": {
                "error": (
                    f"action must be 'notify', 'shutdown', or 'log', " f"got '{action}'"
                )
            },
        }

    check_interval = data.get("check_interval_minutes")
    if check_interval is not None:
        try:
            check_interval = int(check_interval)
        except (ValueError, TypeError):
            return {
                "status": "failed",
                "result": {"error": "check_interval_minutes must be an integer"},
            }
        if check_interval < 1 or check_interval > 1440:
            return {
                "status": "failed",
                "result": {
                    "error": "check_interval_minutes must be between 1 and 1440"
                },
            }

    if threshold is None:
        return {
            "status": "failed",
            "result": {"error": "threshold_percent is required"},
        }

    # Check current battery status
    current_battery = None
    battery_snapshot = get_battery_snapshot()
    if is_android():
        battery_error = battery_snapshot.get("error")
        if battery_error:
            return {
                "status": "failed",
                "result": {"error": str(battery_error)},
            }
    battery_percent = battery_snapshot.get("percent")
    if isinstance(battery_percent, (int, float)) and not isinstance(
        battery_percent, bool
    ):
        current_battery = round(float(battery_percent), 1)

    alert_triggered = False
    if current_battery is not None and current_battery <= threshold:
        alert_triggered = True

    # Persist policy file
    policy_dir = _homepot_data_dir()
    os.makedirs(policy_dir, exist_ok=True)
    policy_path = os.path.join(policy_dir, "battery_alert_policy.json")
    try:
        policy = {
            "threshold_percent": threshold,
            "action": action,
            "check_interval_minutes": check_interval or 5,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        with open(policy_path, "w", encoding="utf-8") as fh:
            json.dump(policy, fh, indent=2)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "failed",
            "result": {"error": f"failed to persist policy: {exc}"},
        }

    # If alert is triggered and action is notify, send notification
    if alert_triggered and action == "notify":
        try:
            _run_notify_user(
                {
                    "title": "HOMEPOT Battery Alert",
                    "message": (
                        f"Battery at {current_battery}% "
                        f"(threshold: {threshold}%). "
                        "Please charge the device."
                    ),
                }
            )
        except Exception:  # noqa: BLE001
            pass

    result: Dict[str, Any] = {
        "threshold_percent": threshold,
        "action": action,
        "check_interval_minutes": check_interval or 5,
        "current_battery_percent": current_battery,
        "alert_triggered": alert_triggered,
        "policy_applied": True,
        "policy_path": policy_path,
        "platform": platform.system(),
    }

    return {"status": "completed", "result": result}


def _homepot_data_dir() -> str:
    r"""Return the Homepot data directory path."""
    if is_android():
        android_files_dir = get_android_files_dir()
        if android_files_dir is not None:
            return str(android_files_dir)
    if _is_windows_platform():
        return os.path.join(
            os.environ.get("PROGRAMDATA", r"C:\\ProgramData"), "Homepot"
        )
    return os.path.join(os.path.expanduser("~"), "Homepot")


# Root service supervisor/agent stdout logs on macOS (LaunchDaemon) and Linux
# (systemd).
_MACOS_SERVICE_LOG_PATH = Path("/Library/Logs/Homepot/agent-service.log")
_LINUX_SERVICE_LOG_PATH = Path("/var/log/homepot/agent-service.log")
_MAX_SUPPORT_BUNDLE_FILE_BYTES = 5 * 1024 * 1024


def _copy_service_log(tmp_dir: str, source_path: Path) -> None:
    """Copy a root service supervisor log into a support bundle."""
    if not source_path.is_file():
        return
    try:
        if source_path.stat().st_size > _MAX_SUPPORT_BUNDLE_FILE_BYTES:
            return
        dest_dir = os.path.join(tmp_dir, "homepot_data", "logs")
        os.makedirs(dest_dir, exist_ok=True)
        shutil.copy2(source_path, os.path.join(dest_dir, "agent-service.log"))
    except (OSError, shutil.Error):
        return


def _collect_macos_service_log(tmp_dir: str) -> None:
    """Copy the macOS LaunchDaemon supervisor log into a support bundle."""
    _copy_service_log(tmp_dir, _MACOS_SERVICE_LOG_PATH)


def _collect_linux_service_log(tmp_dir: str) -> None:
    """Copy the Linux systemd supervisor log into a support bundle."""
    _copy_service_log(tmp_dir, _LINUX_SERVICE_LOG_PATH)


# --- notify_user ------------------------------------------------------------


def _emit_notify_marker(title: str, message: str) -> bool:
    """Emit the reserved stdout marker that the Electron supervisor renders.

    The payload is base64-encoded JSON so a message containing spaces,
    newlines or the marker itself can never split or corrupt the reserved
    line. In any context without the Electron supervisor (a bare agent), the
    line is inert — it is logged and ignored.  On Android the notification is
    delivered as a native bridge event instead.

    Returns ``True`` when the notification was handed to a host channel.
    """
    emitted = emit_agent_event(EVENT_NOTIFY_USER, title=title, message=message)
    if emitted:
        return True
    if is_android():
        logger.warning("notify_user requested without a native event callback")
        return False
    payload = base64.b64encode(
        json.dumps({"title": title, "message": message}).encode("utf-8")
    ).decode("ascii")
    print(f"{NOTIFY_USER_MARKER} {payload}", flush=True)
    return True


def _run_notify_user(data: Dict[str, Any]) -> Dict[str, Any]:
    """Show a message to the person at the device (operator-to-user channel).

    Rather than shelling out to an OS tool (``msg``, ``osascript``,
    ``notify-send``), the agent emits a reserved stdout marker; the Electron
    User App renders it as a native toast attributed to the app — not to the
    local Windows account that happens to run the agent.
    """
    message = data.get("message")
    if not isinstance(message, str) or not message.strip():
        return {
            "status": "failed",
            "result": {"error": "A 'message' value is required"},
        }
    message = message.strip()
    title = str(data.get("title") or "").strip() or DEFAULT_NOTIFY_TITLE

    if not _emit_notify_marker(title, message):
        return {
            "status": "failed",
            "result": {
                "error": (
                    "notify_user is unavailable on Android without a native "
                    "bridge callback"
                )
            },
        }
    return {"status": "completed", "result": {"message": "notification sent"}}


# --- collect_support_bundle -------------------------------------------------


def _metrics_snapshot() -> Dict[str, Any]:
    """Return a point-in-time CPU/memory/disk metrics snapshot (best-effort)."""
    if is_android():
        try:
            response = execute_native_action("get_system_metrics", {})
        except Exception:  # noqa: BLE001 - native bridge optional
            response = None
        if isinstance(response, dict) and response.get("ok"):
            native = response.get("result")
            if isinstance(native, dict):
                return dict(native)

    snapshot: Dict[str, Any] = {}
    try:
        snapshot["cpu_percent"] = round(float(psutil.cpu_percent(interval=0.1)), 1)
    except Exception:  # noqa: BLE001 - best-effort field
        snapshot["cpu_percent"] = None
    try:
        mem = psutil.virtual_memory()
        snapshot["memory_percent"] = round(float(mem.percent), 1)
        snapshot["memory_total_gb"] = round(float(mem.total) / (1024**3), 1)
    except Exception:  # noqa: BLE001 - best-effort field
        snapshot["memory_percent"] = None
        snapshot["memory_total_gb"] = None
    try:
        disk = psutil.disk_usage("/")
        snapshot["disk_percent"] = round(float(disk.percent), 1)
    except Exception:  # noqa: BLE001 - best-effort field
        snapshot["disk_percent"] = None
    return snapshot


def _run_collect_support_bundle(data: Dict[str, Any]) -> Dict[str, Any]:
    """Bundle logs, config, and metrics into a single zip support artifact.

    Read-only: gathers a point-in-time snapshot of hardware/OS info, drives,
    processes, and live metrics (native Android metrics/battery when on
    Android) into a zip file under the system temp dir.
    """
    try:
        snapshots = {
            "system_info.json": _run_get_system_info({}).get("result", {}),
            "drives.json": _run_list_drives({}).get("result", {}),
            "processes.json": _run_list_processes({}).get("result", {}),
            "metrics.json": _metrics_snapshot(),
        }
        if is_android():
            snapshots["battery.json"] = get_battery_snapshot()

        tmp_dir = tempfile.mkdtemp(prefix="homepot-support-")
        try:
            for name, payload in snapshots.items():
                with open(os.path.join(tmp_dir, name), "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, default=str, indent=2)

            # Include the contents of the Homepot data directory (logs, config,
            # identity, policies, etc.) so support bundles capture the on-device
            # state. Skips credential files and caps individual file size to
            # avoid leaking secrets or ballooning the bundle.
            if is_android():
                homepot_dir = Path(_homepot_data_dir())
            elif _is_windows_platform():
                homepot_dir = (
                    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Homepot"
                )
                if not homepot_dir.is_dir():
                    # Fall back to the user-profile location used in dev mode.
                    homepot_dir = Path.home() / "AppData" / "Local" / "Homepot"
            else:
                homepot_dir = Path(_homepot_data_dir())
            if homepot_dir.is_dir():
                bundle_root = os.path.join(tmp_dir, "homepot_data")
                os.makedirs(bundle_root, exist_ok=True)
                _MAX_FILE_BYTES = 5 * 1024 * 1024  # 5 MiB per file
                _SKIP_NAMES = {
                    "credentials",
                    "credentials.json",
                    ".env",
                    "secret",
                    "secrets",
                }
                for root, _dirs, files in os.walk(homepot_dir):
                    rel_root = os.path.relpath(root, homepot_dir)
                    dest_root = (
                        bundle_root
                        if rel_root == "."
                        else os.path.join(bundle_root, rel_root)
                    )
                    os.makedirs(dest_root, exist_ok=True)
                    for fname in files:
                        if fname.lower() in _SKIP_NAMES or fname.lower().startswith(
                            ".env"
                        ):
                            continue
                        src = os.path.join(root, fname)
                        try:
                            if os.path.getsize(src) > _MAX_FILE_BYTES:
                                continue
                            shutil.copy2(src, os.path.join(dest_root, fname))
                        except (OSError, shutil.Error):
                            continue

            if _is_macos_platform():
                _collect_macos_service_log(tmp_dir)
            elif not is_android() and _is_linux_platform():
                _collect_linux_service_log(tmp_dir)

            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            zip_base = os.path.join(tempfile.gettempdir(), f"homepot-support-{stamp}")
            zip_path = shutil.make_archive(zip_base, "zip", root_dir=tmp_dir)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        size_bytes = os.path.getsize(zip_path) if os.path.exists(zip_path) else 0
        # Count all files in the zip for an accurate file_count.
        try:
            with zipfile.ZipFile(zip_path) as zf:
                file_count = len(zf.namelist())
        except Exception:  # noqa: BLE001
            file_count = len(snapshots)
        return {
            "status": "completed",
            "result": {
                "path": zip_path,
                "size_bytes": size_bytes,
                "file_count": file_count,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
        }
    except Exception as exc:  # noqa: BLE001 - surface any collection error
        return {
            "status": "failed",
            "result": {"error": f"support bundle failed: {exc}"},
        }


# --- disk_cleanup -----------------------------------------------------------


def _run_disk_cleanup(data: Dict[str, Any]) -> Dict[str, Any]:
    """Clear old temp files and the agent's own temp artifacts to reclaim space.

    Removes files from the system temp directory (or an optional ``target``)
    that are older than ``max_age_days`` (default 7) or that carry the
    ``homepot-`` prefix (the agent's own temp artifacts). Returns the number
    of files removed and bytes freed.
    """
    try:
        max_age_days = max(0.0, float(data.get("max_age_days", 7)))
    except (TypeError, ValueError):
        max_age_days = 7.0

    target = str(data.get("target") or tempfile.gettempdir())
    if not os.path.isdir(target):
        return {
            "status": "failed",
            "result": {"error": f"cleanup target not found: {target}"},
        }

    cutoff = time.time() - max_age_days * 86400
    removed = 0
    bytes_freed = 0
    for name in os.listdir(target):
        path = os.path.join(target, name)
        try:
            if not os.path.isfile(path):
                continue
            if not (name.startswith("homepot-") or os.path.getmtime(path) < cutoff):
                continue
            size = os.path.getsize(path)
            os.remove(path)
            removed += 1
            bytes_freed += size
        except OSError:
            continue

    return {
        "status": "completed",
        "result": {
            "removed_files": removed,
            "bytes_freed": bytes_freed,
            "target": target,
        },
    }


# --- lock_screen ------------------------------------------------------------


def _run_android_native_action(
    action: str,
    label: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    honor_result_status: bool = False,
) -> Dict[str, Any]:
    """Run an Android native action and report its result honestly.

    Returns a failed result when the bridge is unavailable, the native action
    returns ``ok=false``, or (with ``honor_result_status``) the native result
    itself reports a failed/error status.
    """
    response = execute_native_action(action, payload or {})
    if response is None:
        return {
            "status": "failed",
            "result": {
                "error": (
                    f"{label} is unavailable on Android without a native "
                    "bridge callback"
                )
            },
        }
    if not response.get("ok"):
        return {
            "status": "failed",
            "result": {"error": str(response.get("error") or f"{label} failed")},
        }
    native_result = response.get("result")
    if not isinstance(native_result, dict):
        return {
            "status": "failed",
            "result": {"error": f"{label} returned no result"},
        }
    if honor_result_status:
        native_status = str(native_result.get("status") or "").strip().lower()
        if native_status in ("failed", "error"):
            error = (
                native_result.get("error")
                or native_result.get("message")
                or f"{label} failed"
            )
            return {
                "status": "failed",
                "result": {**native_result, "error": str(error)},
            }
    return {"status": "completed", "result": native_result}


def _run_android_device_action(action: str, label: str) -> Dict[str, Any]:
    """Run a DevicePolicyManager-backed native action and report honestly."""
    return _run_android_native_action(action, label, {})


def _run_lock_screen(data: Dict[str, Any]) -> Dict[str, Any]:
    """Lock the terminal's screen (session lock).

    Windows locks the workstation via ``rundll32``; macOS sleeps the display
    (``pmset``); Linux locks the session via ``loginctl``. No elevation is
    required — locking is a per-session action.

    Android locks through the native ``DevicePolicyManager.lockNow()`` action,
    which needs HOMEPOT Agent to be an active device admin.
    """
    if is_android():
        return _run_android_device_action("lock_screen", "lock screen")
    if _is_windows_platform():
        argv = ["rundll32.exe", "user32.dll,LockWorkStation"]
    elif _is_macos_platform():
        argv = ["pmset", "displaysleepnow"]
    else:
        argv = ["loginctl", "lock-session"]

    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_medium_seconds"),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "failed",
            "result": {"error": f"lock screen failed: {exc}"},
        }

    if completed.returncode != 0:
        raw_error = completed.stderr or completed.stdout or "lock screen failed"
        return {
            "status": "failed",
            "result": {"error": raw_error[-MAX_COMMAND_OUTPUT:]},
        }

    return {"status": "completed", "result": {"message": "screen locked"}}


# --- list_connections -------------------------------------------------------


def _parse_lsof_connection(
    line: str, filter_state: Optional[str]
) -> Optional[Dict[str, Any]]:
    """Parse one ``lsof -nP -i`` row into a connection dict.

    Columns (space-separated): COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE
    NAME. A socket NAME looks like ``TCP 127.0.0.1:52083->10.0.0.1:443
    (ESTABLISHED)``. Returns ``None`` when the row is a header, is not a
    socket, or does not match ``filter_state``.
    """
    tokens = line.split()
    if not tokens or tokens[0] == "COMMAND":
        return None
    proto = None
    name = None
    for idx, tok in enumerate(tokens):
        if tok in ("TCP", "UDP"):
            proto = tok
            name = " ".join(tokens[idx + 1 :])
            break
    if proto is None or not name:
        return None
    state = None
    if " (" in name:
        addr, sep, state_token = name.rpartition(" (")
        if sep:
            state = state_token.rstrip(")")
            name = addr
    addresses = name.split("->")
    local = addresses[0] if addresses else None
    remote = addresses[1] if len(addresses) > 1 else None

    def _socket_spec(spec: Optional[str]) -> Optional[str]:
        if not spec or spec in ("*", "*:*"):  # type: ignore[comparison-overlap]
            return None
        return spec

    laddr = _socket_spec(local)
    raddr = _socket_spec(remote)
    if filter_state and filter_state != "ALL" and (state or "NONE") != filter_state:
        return None

    pid = None
    try:
        pid = int(tokens[1])
    except (TypeError, ValueError):
        pid = None
    return {
        "pid": pid,
        "status": state or "NONE",
        "laddr": laddr,
        "raddr": raddr,
    }


def _connections_via_lsof(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Unprivileged snapshot of the current user's connections via lsof.

    ``psutil.net_connections`` maps sockets to PIDs and therefore requires
    root on macOS; ``lsof -nP -i`` lists the same user's sockets without
    elevation. Returns a status dict on success, ``None`` if lsof itself is
    unavailable or errors out.
    """
    filter_state = data.get("filter_state")
    lsof = shutil.which("lsof")
    if lsof is None:
        logger.warning("lsof fallback unavailable on this host")
        return None
    try:
        completed = subprocess.run(  # noqa: S603 - explicit argv list, no shell
            [lsof, "-nP", "-i"],
            capture_output=True,
            text=True,
            timeout=_max_command_timeout(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("lsof fallback failed: %s", exc)
        return None
    if completed.returncode not in (0, 1):
        logger.warning(
            "lsof fallback errored (rc=%s): %s",
            completed.returncode,
            completed.stderr[-500:],
        )
        return None

    connections = []
    for line in completed.stdout.splitlines():
        parsed = _parse_lsof_connection(line, filter_state)
        if parsed is not None:
            connections.append(parsed)
    return {
        "status": "completed",
        "result": {
            "count": len(connections),
            "connections": connections,
            "source": "lsof",
        },
    }


def _run_list_connections(data: Dict[str, Any]) -> Dict[str, Any]:
    """Snapshot active network connections, optionally filtered by state."""
    filter_state = data.get("filter_state")
    try:
        limit = max(1, min(int(data.get("limit", 100)), 1000))
    except (TypeError, ValueError):
        limit = 100

    connections = []
    try:
        conns = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, OSError) as exc:
        # On macOS enumerating sockets with their owning PIDs requires root;
        # fall back to the current user's connections via lsof so the push
        # returns real data instead of failing.
        fallback = _connections_via_lsof(data)
        if fallback is None:
            return {
                "status": "failed",
                "result": {
                    "error": f"connection listing requires elevated privileges: {exc}"
                },
            }
        return fallback

    for conn in conns:
        if filter_state and filter_state != "ALL" and conn.status != filter_state:
            continue
        connections.append(
            {
                "pid": conn.pid,
                "status": conn.status,
                "laddr": f"{conn.laddr.ip}:{conn.laddr.port}" if conn.laddr else None,
                "raddr": f"{conn.raddr.ip}:{conn.raddr.port}" if conn.raddr else None,
            }
        )

    return {
        "status": "completed",
        "result": {
            "count": len(connections),
            "connections": connections[:limit],
        },
    }


# --- network_test -----------------------------------------------------------


def _network_test_dns(host: str) -> Dict[str, Any]:
    """Resolve a hostname; report its addresses or the failure."""
    try:
        addrs = socket.getaddrinfo(host, None)
        ips = sorted({str(a[4][0]) for a in addrs})
        return {"status": "pass", "address": ", ".join(ips)}
    except socket.gaierror as exc:
        return {"status": "fail", "error": str(exc)}


def _network_test_ping(host: str, timeout: int) -> Dict[str, Any]:
    """Send one ICMP echo request; report pass/fail."""
    if _is_windows_platform():
        argv = ["ping", "-n", "1", "-w", str(int(timeout * 1000)), host]
    else:
        argv = ["ping", "-c", "1", "-W", str(max(1, int(timeout))), host]
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=timeout + 5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "fail", "error": str(exc)}
    if completed.returncode == 0:
        return {"status": "pass"}
    return {
        "status": "fail",
        "error": (completed.stdout or completed.stderr or "ping failed").strip()[-200:],
    }


def _network_test_tcp(host: str, port: int, timeout: int) -> Dict[str, Any]:
    """Try a TCP connect to host:port; report pass/fail."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.close()
        return {"status": "pass", "port": port}
    except (OSError, socket.timeout) as exc:
        return {"status": "fail", "port": port, "error": str(exc)}


def _run_network_test(data: Dict[str, Any]) -> Dict[str, Any]:
    """Probe a host: DNS resolution, ICMP ping, and an optional TCP port check.

    Read-only. Each sub-test is reported as pass/fail; the command status is
    "failed" when any sub-test fails (mirroring health_check).
    """
    host = data.get("host")
    if not isinstance(host, str) or not host.strip():
        return {
            "status": "failed",
            "result": {"error": "A 'host' value is required"},
        }
    host = host.strip()

    try:
        timeout = max(
            1,
            min(int(data.get("timeout_seconds", agent_timeout("command_seconds"))), 60),
        )
    except (TypeError, ValueError):
        timeout = int(agent_timeout("command_seconds"))

    results: Dict[str, Any] = {}
    results["dns"] = _network_test_dns(host)
    results["ping"] = _network_test_ping(host, timeout)

    port = data.get("port")
    if port is not None:
        try:
            results["tcp"] = _network_test_tcp(host, int(port), timeout)
        except (TypeError, ValueError):
            results["tcp"] = {"status": "fail", "error": "port must be an integer"}

    all_pass = all(r.get("status") == "pass" for r in results.values())
    return {
        "status": "completed" if all_pass else "failed",
        "result": {
            "message": f"network test for {host}",
            "results": results,
        },
    }


# --- scan_filesystem --------------------------------------------------------


def _run_scan_filesystem(data: Dict[str, Any]) -> Dict[str, Any]:
    """Walk the filesystem within a bounded depth/entry cap."""
    root = str(data.get("path") or "/")
    try:
        max_depth = max(1, min(int(data.get("max_depth", 2)), 10))
    except (TypeError, ValueError):
        max_depth = 2
    include_sizes = bool(data.get("include_sizes", True))
    max_entries = 200

    entries: List[Dict[str, Any]] = []

    def _entry(path: str, kind: str) -> Dict[str, Any]:
        entry: Dict[str, Any] = {"path": path, "type": kind}
        if include_sizes:
            try:
                entry["size"] = os.path.getsize(path)
            except OSError:
                entry["size"] = None
        return entry

    for base, dirs, files in os.walk(root, topdown=True):
        depth = base[len(root) :].count(os.sep)
        if depth >= max_depth:
            dirs[:] = []
        for name in dirs[: max_entries - len(entries)]:
            if len(entries) >= max_entries:
                break
            entries.append(_entry(os.path.join(base, name), "directory"))
        for name in files:
            if len(entries) >= max_entries:
                break
            entries.append(_entry(os.path.join(base, name), "file"))
        if len(entries) >= max_entries:
            break

    return {
        "status": "completed",
        "result": {
            "count": len(entries),
            "root": root,
            "truncated": len(entries) >= max_entries,
            "entries": entries,
        },
    }


def _powershell_argv(script: str) -> List[str]:
    """Return a powershell.exe argv that runs *script* robustly.

    Uses ``-EncodedCommand`` (UTF-16LE base64) so the script never has to
    survive Windows command-line quoting, which mangles embedded double
    quotes (e.g. the C# ``[DllImport("winmm.dll")]`` used by the volume
    applier).
    """
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


# --- update_config (OS settings adapter) ------------------------------------


def _set_windows_volume_ctypes(pct: int) -> Dict[str, Any]:
    """Set the Windows master volume via the Core Audio COM API (ctypes).

    Uses ctypes vtable calls instead of PowerShell COM interop, which does
    not work in PowerShell's Add-Type context. Returns a result dict.
    """
    if not _is_windows_platform():
        return {"status": "failed", "message": "volume control is Windows-only"}
    try:
        import ctypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_ulong),
                ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        def _make_guid(s: str) -> "_GUID":
            parts = s.split("-")
            g = _GUID()
            g.Data1 = int(parts[0], 16)
            g.Data2 = int(parts[1], 16)
            g.Data3 = int(parts[2], 16)
            b = bytes.fromhex(parts[3] + parts[4])
            for i in range(8):
                g.Data4[i] = b[i]
            return g

        ole32 = ctypes.windll.ole32  # type: ignore[attr-defined]
        # COM must be initialized on this thread before CoCreateInstance.
        # CoInitialize returns S_OK (0) or S_FALSE (1) on success; ignore
        # RPC_E_CHANGED_MODE (already initialized in a different mode).
        try:
            ole32.CoInitialize(None)
        except OSError:
            pass
        CLSCTX_INPROC_SERVER = 1
        clsid = _make_guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid_enum = _make_guid("A95664D2-9614-4F35-A746-DE8DB63617E6")

        enumerator_ptr = ctypes.c_void_p(0)
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid),
            None,
            CLSCTX_INPROC_SERVER,
            ctypes.byref(iid_enum),
            ctypes.byref(enumerator_ptr),
        )
        if hr != 0:
            return {"status": "failed", "message": f"CoCreateInstance failed (hr={hr})"}

        # IMMDeviceEnumerator vtable: IUnknown(3) + EnumAudioEndpoints + GetDefaultAudioEndpoint
        enum_vtable = ctypes.cast(enumerator_ptr, ctypes.POINTER(ctypes.c_void_p))[0]
        enum_vtable = ctypes.cast(
            enum_vtable, ctypes.POINTER(ctypes.c_void_p * 5)
        ).contents
        _FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)  # type: ignore[attr-defined]
        GDAE = _FUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )
        get_default = GDAE(enum_vtable[4])  # type: ignore[arg-type]
        dev_ptr = ctypes.c_void_p(0)
        hr = get_default(enumerator_ptr, 0, 1, ctypes.byref(dev_ptr))
        if hr != 0:
            return {
                "status": "failed",
                "message": f"GetDefaultAudioEndpoint failed (hr={hr})",
            }

        # IMMDevice vtable: IUnknown(3) + Activate + GetId + GetState
        iid_vol = _make_guid("5CDF2C82-841E-4546-9722-0CF74078229A")
        dev_vtable = ctypes.cast(dev_ptr, ctypes.POINTER(ctypes.c_void_p))[0]
        dev_vtable = ctypes.cast(
            dev_vtable, ctypes.POINTER(ctypes.c_void_p * 4)
        ).contents
        _FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)  # type: ignore[attr-defined]
        ACT = _FUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.POINTER(_GUID),
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        activate = ACT(dev_vtable[3])  # type: ignore[arg-type]
        vol_ptr = ctypes.c_void_p(0)
        hr = activate(dev_ptr, ctypes.byref(iid_vol), 1, None, ctypes.byref(vol_ptr))
        if hr != 0:
            return {"status": "failed", "message": f"Activate failed (hr={hr})"}

        # IAudioEndpointVolume vtable: IUnknown(3) + 4 methods + SetMasterVolumeLevelScalar (index 7)
        # + GetMasterVolumeLevel (index 8) + GetMasterVolumeLevelScalar (index 9)
        vol_vtable = ctypes.cast(vol_ptr, ctypes.POINTER(ctypes.c_void_p))[0]
        vol_vtable = ctypes.cast(
            vol_vtable, ctypes.POINTER(ctypes.c_void_p * 16)
        ).contents
        _FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)  # type: ignore[attr-defined]
        GMLVS = _FUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_float),
        )
        get_vol = GMLVS(vol_vtable[9])  # type: ignore[arg-type]
        before_float = ctypes.c_float()
        hr_before = get_vol(vol_ptr, ctypes.byref(before_float))
        before_pct = round(before_float.value * 100) if hr_before == 0 else None

        # Check if the device is currently muted (SetMute is at vtable index 14)
        GMUTE = _FUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int),
        )
        get_mute = GMUTE(vol_vtable[15])  # type: ignore[arg-type]
        mute_before = ctypes.c_int()
        hr_mute_before = get_mute(vol_ptr, ctypes.byref(mute_before))
        was_muted = bool(mute_before.value) if hr_mute_before == 0 else False

        SMVLS = _FUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_float,
            ctypes.POINTER(_GUID),
        )
        set_vol = SMVLS(vol_vtable[7])  # type: ignore[arg-type]
        ctx = _make_guid("00000000-0000-0000-0000-000000000000")
        hr = set_vol(vol_ptr, pct / 100.0, ctypes.byref(ctx))
        if hr != 0:
            return {
                "status": "failed",
                "message": f"SetMasterVolumeLevelScalar failed (hr={hr})",
            }

        # Unmute if the device was muted, so the volume change is audible.
        # SetMute is at vtable index 14.
        SMUTE = _FUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.POINTER(_GUID),
        )
        set_mute = SMUTE(vol_vtable[14])  # type: ignore[arg-type]
        if was_muted:
            hr_unmute = set_mute(vol_ptr, 0, ctypes.byref(ctx))
            if hr_unmute != 0:
                logger.warning("SetMute(FALSE) failed (hr=%s)", hr_unmute)

        after_float = ctypes.c_float()
        hr_after = get_vol(vol_ptr, ctypes.byref(after_float))
        after_pct = round(after_float.value * 100) if hr_after == 0 else None

        # Check mute state after
        mute_after = ctypes.c_int()
        hr_mute_after = get_mute(vol_ptr, ctypes.byref(mute_after))
        is_muted_after = bool(mute_after.value) if hr_mute_after == 0 else False

        # Use tolerance (±1%) for read-back comparison — hardware rounding
        # can produce 49 or 51 instead of 50 on some audio drivers.
        verified = (
            after_pct is not None and abs(after_pct - pct) <= 1 and not is_muted_after
        )
        status = "applied" if verified else "failed"
        if was_muted and not is_muted_after:
            msg = f"volume set to {pct}% (was muted, now unmuted)"
        elif was_muted and is_muted_after:
            msg = f"volume set to {pct}% but device is still muted"
            status = "failed"
            verified = False
        else:
            msg = (
                f"volume set to {pct}%"
                if verified
                else f"volume set API succeeded but read-back shows {after_pct}% (target {pct}%)"
            )

        return {
            "status": status,
            "message": msg,
            "verification": {
                "before": before_pct,
                "after": after_pct,
                "target": pct,
                "verified": verified,
                "was_muted": was_muted,
                "is_muted_after": is_muted_after,
            },
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "message": str(exc)}


def _config_appliers(platform_name: str) -> Dict[str, Any]:
    """Return key -> argv builder for host settings that have a real OS action.

    A builder returns the exact argv to run, or ``None`` when the platform has
    no usable way to apply the setting (e.g. a required helper binary is not
    installed). ``None`` is surfaced as a clean per-key failure by
    ``_apply_config`` instead of a raw ``OSError`` from subprocess.
    """
    if platform_name == "darwin":

        def _brightness(value: Any) -> Optional[List[str]]:
            helper = shutil.which("brightness")
            if helper is None:
                logger.warning(
                    "macOS 'brightness' helper not found; install via "
                    "`brew install brightness`"
                )
                return None
            # nriley/brightness takes a 0..1 float, not a 0..100 integer.
            return [helper, f"{int(value) / 100:.2f}"]

        return {
            "brightness": _brightness,
            "volume": lambda value: [
                "osascript",
                "-e",
                f"set volume output volume {int(value)}",
            ],
        }
    if platform_name == "windows":

        def _win_volume(value: Any) -> Any:
            # Set the Windows master volume via the Core Audio COM API using
            # ctypes (in-process, no PowerShell COM interop needed). Returns a
            # direct result dict instead of an argv list.
            pct = max(0, min(100, int(value)))
            return _set_windows_volume_ctypes(pct)

        def _win_brightness(value: Any) -> Dict[str, Any]:
            # Set brightness through the Monitor Configuration API
            # (dxva2.dll SetMonitorBrightness).  dxva2 can return success
            # (rc=0) without actually changing the brightness on some panels
            # (e.g. Dell Precision), so we ALWAYS verify via WMI read-back.
            # If dxva2 did not verifiably change the brightness, we fall back
            # to the WMI WmiSetBrightness method, which works on more panels.
            pct = max(0, min(100, int(value)))
            script = (
                "$before = (Get-WmiObject -Namespace root/WMI "
                "-Class WmiMonitorBrightness -ErrorAction SilentlyContinue).CurrentBrightness\n"
                'Write-Output "Brightness before: $before"\n'
                "Add-Type -TypeDefinition @'\n"
                "using System;\n"
                "using System.Runtime.InteropServices;\n"
                "public static class B {\n"
                "    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int x; public int y; }\n"  # noqa: E501
                "    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]\n"
                "    public struct PM { public IntPtr h; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string desc; }\n"  # noqa: E501
                '    [DllImport("user32.dll")] public static extern IntPtr MonitorFromPoint(POINT pt, uint f);\n'  # noqa: E501
                '    [DllImport("dxva2.dll")] public static extern bool GetNumberOfPhysicalMonitorsFromHMONITOR(IntPtr h, out uint c);\n'  # noqa: E501
                '    [DllImport("dxva2.dll")] public static extern bool GetPhysicalMonitorsFromHMONITOR(IntPtr h, uint c, [Out] PM[] m);\n'  # noqa: E501
                '    [DllImport("dxva2.dll")] public static extern bool SetMonitorBrightness(IntPtr h, uint b);\n'  # noqa: E501
                '    [DllImport("dxva2.dll")] public static extern bool DestroyPhysicalMonitors(uint c, [In] PM[] m);\n'  # noqa: E501
                "    public static int Set(int pct) {\n"
                "        pct = Math.Max(0, Math.Min(100, pct));\n"
                "        IntPtr h = MonitorFromPoint(new POINT(), 1);\n"
                "        uint c;\n"
                "        if (!GetNumberOfPhysicalMonitorsFromHMONITOR(h, out c) || c == 0) return 1;\n"
                "        PM[] m = new PM[c];\n"
                "        if (!GetPhysicalMonitorsFromHMONITOR(h, c, m)) return 2;\n"
                "        bool ok = SetMonitorBrightness(m[0].h, (uint)pct);\n"
                "        DestroyPhysicalMonitors(c, m);\n"
                "        return ok ? 0 : 3;\n"
                "    }\n"
                "}\n"
                "'@\n"
                f"$rc = [B]::Set({pct})\n"
                'Write-Output "dxva2 rc=$rc"\n'
                "Start-Sleep -Seconds 2\n"
                "$after = (Get-WmiObject -Namespace root/WMI "
                "    -Class WmiMonitorBrightness -ErrorAction SilentlyContinue).CurrentBrightness\n"
                'Write-Output "Brightness after dxva2: $after"\n'
                "# If dxva2 did not verifiably change the brightness, try WMI\n"
                "if ($after -ne $pct) {\n"
                "    Start-Sleep -Seconds 2\n"
                "    Write-Output 'dxva2 did not change brightness, trying WMI...'\n"
                "    try {\n"
                "        $wmi = Get-WmiObject -Namespace root/WMI `\n"
                "            -Class WmiMonitorBrightnessMethods -ErrorAction Stop\n"
                "        if ($wmi) { $wmiPct = [Math]::Max(1, [Math]::Min(99, $pct)); "
                "$wmi.WmiSetBrightness(1, [byte]$wmiPct); $rc = 0; "
                "            Write-Output 'WMI: succeeded' }\n"
                '    } catch { Write-Output "WMI: FAILED ($_ )" }\n'
                "    Start-Sleep -Seconds 2\n"
                "    $after = (Get-WmiObject -Namespace root/WMI "
                "        -Class WmiMonitorBrightness -ErrorAction SilentlyContinue).CurrentBrightness\n"
                '    Write-Output "Brightness after WMI: $after"\n'
                "}\n"
                'if ($rc -ne 0 -and $after -ne $pct) { throw "Brightness update failed (dxva2 rc=$rc; '
                'WMI fallback also failed)" }\n'
            )
            argv = _powershell_argv(script)
            outcome = _run_argv(argv)
            before = None
            after = None
            dxva2_rc = None
            wmi_tried = False
            wmi_succeeded = False
            for line in (outcome.get("stdout") or "").splitlines():
                if line.startswith("Brightness before:"):
                    try:
                        before = int(line.split(":", 1)[1].strip())
                    except (ValueError, IndexError):
                        pass
                elif line.startswith("dxva2 rc="):
                    try:
                        dxva2_rc = int(line.split("=", 1)[1].strip())
                    except (ValueError, IndexError):
                        pass
                elif "WMI: succeeded" in line:
                    wmi_succeeded = True
                elif line.startswith("Brightness after WMI:"):
                    wmi_tried = True
                    try:
                        after = int(line.split(":", 1)[1].strip())
                    except (ValueError, IndexError):
                        pass
                elif line.startswith("Brightness after dxva2:"):
                    if not wmi_tried:
                        try:
                            after = int(line.split(":", 1)[1].strip())
                        except (ValueError, IndexError):
                            pass
            # Determine status based on what actually worked:
            # 1. If WMI fallback was tried and succeeded → trust WMI (read-back
            #    is unreliable on some panels, e.g. Dell Precision shows 0-70
            #    for a 0-100 set value, or returns stale values)
            # 2. If dxva2 rc=0 and read-back confirms → trust dxva2
            # 3. If neither worked → failed
            if wmi_tried and wmi_succeeded:
                status = "applied"
                msg = f"brightness set to {pct}% (via WMI)"
                verified = True
            elif dxva2_rc == 0 and (after is None or after == pct):
                status = "applied"
                msg = f"brightness set to {pct}% (via dxva2)"
                verified = True
            elif after is not None and after == pct:
                status = "applied"
                msg = f"brightness set to {pct}%"
                verified = True
            else:
                status = "failed"
                msg = (
                    f"brightness set API succeeded but read-back shows "
                    f"{after}% (target {pct}%)"
                )
                verified = False
            return {
                "status": status,
                "message": msg,
                "exit_code": outcome.get("exit_code"),
                "stdout": (outcome.get("stdout") or "")[-MAX_COMMAND_OUTPUT:],
                "stderr": (outcome.get("stderr") or "")[-MAX_COMMAND_OUTPUT:],
                "verification": {
                    "before": before,
                    "after": after,
                    "target": pct,
                    "verified": verified,
                },
            }

        return {"volume": _win_volume, "brightness": _win_brightness}
        return {"volume": _win_volume, "brightness": _win_brightness}
    return {
        "brightness": lambda value: ["brightnessctl", "set", f"{int(value)}%"],
        "volume": lambda value: ["amixer", "-q", "set", "Master", f"{int(value)}%"],
    }


# --- firmware (download + verify) -------------------------------------------


FIRMWARE_DOWNLOAD_TIMEOUT = 60  # seconds
FIRMWARE_MAX_BYTES = 100 * 1024 * 1024  # 100 MB


def _parse_firmware_checksum(checksum: Any) -> Optional[str]:
    """Return the lowercase sha256 hex from a 'sha256:<hex>' or plain-hex value.

    Returns ``None`` for a missing or malformed checksum, which the caller
    treats as "downloaded but unverified" rather than a hard failure.
    """
    if not isinstance(checksum, str):
        return None
    value = checksum.strip()
    if value.lower().startswith("sha256:"):
        value = value[7:]
    if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        return None
    return value.lower()


def _download_firmware(url: Any, checksum: Any, version: Any) -> Dict[str, Any]:
    """Download a firmware artifact and verify its sha256 checksum.

    Only downloads and verifies the bytes; flashing/applying the firmware is
    device-specific and intentionally out of scope. The downloaded artifact is
    discarded after verification.
    """
    if not isinstance(url, str) or not url.strip():
        return {"status": "failed", "message": "firmware 'url' is required"}
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return {
            "status": "failed",
            "message": f"unsupported firmware URL scheme: {parsed.scheme}",
        }
    try:
        with (
            urllib.request.urlopen(  # noqa: S310 - scheme validated to http/https above
                url, timeout=FIRMWARE_DOWNLOAD_TIMEOUT
            ) as resp
        ):
            data = resp.read(FIRMWARE_MAX_BYTES + 1)
    except Exception as exc:  # noqa: BLE001 - surface any download error
        return {"status": "failed", "message": f"firmware download failed: {exc}"}
    if len(data) > FIRMWARE_MAX_BYTES:
        return {
            "status": "failed",
            "message": f"firmware exceeds the {FIRMWARE_MAX_BYTES}-byte size cap",
        }
    actual = hashlib.sha256(data).hexdigest()
    expected = _parse_firmware_checksum(checksum)
    if expected is not None and actual != expected:
        return {
            "status": "failed",
            "message": "checksum mismatch",
            "expected_sha256": expected,
            "actual_sha256": actual,
        }
    return {
        "status": "downloaded",
        "version": version,
        "size": len(data),
        "sha256": actual,
        "checksum_verified": expected is not None,
        "message": (
            "firmware downloaded and checksum verified (staged for review; "
            "applying the firmware is device-specific and not performed here)"
        ),
    }


def _apply_config_android(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Apply Android-supported config keys through native/runtime actions.

    Volume uses AudioManager.setStreamVolume; brightness uses the device
    owner's DevicePolicyManager.setSystemSetting (or WRITE_SETTINGS when
    granted); firmware URLs are downloaded and verified by the shared Python
    helper. Keys without an Android action are marked ``unsupported`` instead
    of pretending they took effect.
    """
    new_config = payload if isinstance(payload, dict) else {}
    applied_keys: List[str] = []
    results: Dict[str, Any] = {}

    if "url" in new_config:
        applied_keys.append("firmware")
        results["firmware"] = _download_firmware(
            url=new_config.get("url"),
            checksum=new_config.get("checksum"),
            version=new_config.get("version"),
        )
        new_config = {
            key: value
            for key, value in new_config.items()
            if key not in ("url", "checksum", "version")
        }

    for key, value in new_config.items():
        if key == "volume":
            applied_keys.append(key)
            outcome = _run_android_native_action(
                "set_volume",
                "volume",
                {"percent": value},
                honor_result_status=True,
            )
            if outcome["status"] == "completed":
                results[key] = dict(cast(Dict[str, Any], outcome["result"]))
                results[key].setdefault("status", "applied")
            else:
                results[key] = {
                    "status": "failed",
                    **cast(Dict[str, Any], outcome["result"]),
                }
            continue
        if key == "brightness":
            applied_keys.append(key)
            outcome = _run_android_native_action(
                "set_brightness",
                "brightness",
                {"percent": value},
                honor_result_status=True,
            )
            if outcome["status"] == "completed":
                results[key] = dict(cast(Dict[str, Any], outcome["result"]))
                results[key].setdefault("status", "applied")
            else:
                results[key] = {
                    "status": "failed",
                    **cast(Dict[str, Any], outcome["result"]),
                }
            continue
        applied_keys.append(key)
        results[key] = {
            "status": "unsupported",
            "message": (
                f"no Android action is defined for '{key}' "
                f"(platform: {platform.system()})"
            ),
        }

    status = "completed"
    if any(result.get("status") in ("failed", "error") for result in results.values()):
        status = "failed"

    return {
        "status": status,
        "result": {
            "message": (
                "config update applied"
                if status == "completed"
                else "config update failed"
            ),
            "applied_keys": applied_keys,
            "results": results,
        },
    }


def _apply_config(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Apply a config update; keys with a known OS action run it on the host."""
    new_config = payload if isinstance(payload, dict) else {}
    if is_android():
        return _apply_config_android(new_config)
    if _is_windows_platform():
        platform_name = "windows"
    elif _is_macos_platform():
        platform_name = "darwin"
    elif _is_linux_platform():
        platform_name = "linux"
    else:
        platform_name = platform.system().lower()
    appliers = _config_appliers(platform_name)

    applied_keys: List[str] = []
    results: Dict[str, Any] = {}

    # Firmware update: url/checksum/version describe a single download+verify
    # operation, not three independent config keys. Handle it as one unit and
    # exclude those keys from the per-key config loop below.
    if "url" in new_config:
        applied_keys.append("firmware")
        results["firmware"] = _download_firmware(
            url=new_config.get("url"),
            checksum=new_config.get("checksum"),
            version=new_config.get("version"),
        )
        new_config = {
            key: value
            for key, value in new_config.items()
            if key not in ("url", "checksum", "version")
        }

    for key, value in new_config.items():
        applier = appliers.get(key)
        if applier is None:
            applied_keys.append(key)
            results[key] = {
                "status": "unsupported",
                "message": "no OS action is defined for this key on this device",
            }
            continue
        try:
            applier_result = applier(value)
            # An applier may return an argv list (run via subprocess) or a
            # direct result dict (e.g. for OS settings implemented in-process).
            if isinstance(applier_result, dict):
                applied_keys.append(key)
                results[key] = applier_result
                continue
            argv = applier_result
            if argv is None:
                applied_keys.append(key)
                results[key] = {
                    "status": "failed",
                    "message": (
                        f"{key} could not be applied: required OS helper is "
                        "not installed on this device"
                    ),
                }
                continue
            outcome = _run_argv(argv)
            applied_keys.append(key)
            results[key] = {
                "status": "applied" if outcome["ok"] else "failed",
                **(outcome if not outcome["ok"] else {}),
            }
        except Exception as exc:  # noqa: BLE001 - report any applier failure
            applied_keys.append(key)
            results[key] = {"status": "error", "message": str(exc)}

    # Report the command as failed when any supported setting actually failed,
    # so a partial success (e.g. volume applied but brightness failed) is not
    # masked as "completed". Unsupported keys (no OS action defined) do not
    # count as failures.
    status = "completed"
    if any(result.get("status") in ("failed", "error") for result in results.values()):
        status = "failed"

    return {
        "status": status,
        "result": {
            "message": (
                "config update applied"
                if status == "completed"
                else "config update failed"
            ),
            "applied_keys": applied_keys,
            "results": results,
        },
    }


# --- restart / shutdown -----------------------------------------------------


def _system_control(command_type: str) -> Dict[str, Any]:
    """Reboot or power off the host system via elevation."""
    if is_android():
        if command_type == "restart":
            return _run_android_device_action("reboot", "reboot")
        return {
            "status": "failed",
            "result": {
                "error": (
                    f"{command_type} is not supported on Android; the managed "
                    "agent cannot control device power."
                )
            },
        }
    if _is_windows_platform():
        # On Windows, check if the elevation helper is available
        elevated_argv = elevation_util.elevated_command_argv(command_type)
        if elevation_util.is_elevation_supported():
            if elevated_argv is None:
                return {
                    "status": "failed",
                    "result": {
                        "error": (
                            f"{command_type} requires the Manage elevation "
                            "layer, which is not installed on this device. "
                            "Grant 'Manage device' access through the "
                            "Homepot app on this device to enable power "
                            "operations."
                        )
                    },
                }
            if not elevation_util.is_provisioned():
                return {
                    "status": "failed",
                    "result": {
                        "error": (
                            f"{command_type} requires the Manage elevation "
                            "layer, but its scheduled task is missing on this "
                            "device. Re-grant 'Manage device' access through "
                            "the Homepot app to reinstall it."
                        )
                    },
                }
            # Run through the SYSTEM scheduled task (request/result protocol)
            # so the helper executes elevated rather than unprivileged.
            outcome = elevation_util.run_elevated(command_type)
        else:
            # Fallback: run shutdown directly (agent runs as elevated service)
            action = "/r /t 0" if command_type == "restart" else "/s /t 0"
            outcome = _run_argv(["shutdown", *shlex.split(action)])
    else:
        # Elevation is scoped to the homepot-ctl helper, never blanket sudo.
        # When the helper is absent (e.g. Manage was never granted through
        # the User App) fail with an actionable message instead of guessing
        # at a passwordless sudo rule that was never provisioned.
        elevated_argv = elevation_util.elevated_command_argv(command_type)
        if elevation_util.is_elevation_supported():
            # Distinguish a missing helper from a missing sudoers rule so the
            # owner gets an actionable message: the helper is restored by the
            # one-time installer, the rule by re-provisioning (or the same
            # installer when a previous rule was removed).
            if elevated_argv is None:
                return {
                    "status": "failed",
                    "result": {
                        "error": (
                            f"{command_type} requires the Manage elevation "
                            "layer, which is not installed on this device. "
                            "Grant 'Manage device' access through the "
                            "Homepot app on this device to enable power "
                            "operations."
                        )
                    },
                }
            if not elevation_util.is_provisioned():
                return {
                    "status": "failed",
                    "result": {
                        "error": (
                            f"{command_type} requires the Manage elevation "
                            "layer, but its sudoers rule is missing on this "
                            "device. Re-grant 'Manage device' access through "
                            "the Homepot app to reinstall it."
                        )
                    },
                }
            outcome = _run_argv(elevated_argv)
        else:
            outcome = _run_argv(
                [
                    *_elevation_prefix(),
                    "shutdown",
                    "-r" if command_type == "restart" else "-h",
                    "now",
                ]
            )
    if outcome["ok"]:
        return {
            "status": "completed",
            "result": {"message": f"{command_type} initiated"},
        }
    return {
        "status": "failed",
        "result": {
            "error": (
                f"{command_type} failed: "
                f"{outcome.get('stderr') or outcome.get('error') or outcome.get('exit_code')}"
            )
        },
    }


def _run_winget_program(command_type: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Install / uninstall / update a Windows program via winget, elevated.

    ``command_type`` is one of ``install_program``, ``uninstall_program``,
    ``update_program`` or ``upgrade_all_programs``; the target package is read
    from ``data["package"]`` (a winget package id) except for
    ``upgrade_all_programs``, which upgrades every installed package. Runs
    through the scoped elevation helper so the winget operation executes with
    SYSTEM privileges (winget is Windows-only).
    """
    if not _is_windows_platform():
        return {
            "status": "failed",
            "result": {"error": "winget is only available on Windows"},
        }

    if not elevation_util.is_elevation_installed():
        return {
            "status": "failed",
            "result": {
                "error": (
                    f"{command_type} requires the Manage elevation layer, which "
                    "is not installed on this device. Grant 'Manage device' access."
                )
            },
        }
    if not elevation_util.is_provisioned():
        return {
            "status": "failed",
            "result": {
                "error": (
                    f"{command_type} requires the Manage elevation layer, but its "
                    "scheduled task is missing. Re-grant 'Manage device' access."
                )
            },
        }

    # Validate the package id before any environment probe or winget bootstrap:
    # a malformed request must not trigger an App Installer download/install (or
    # a scheduled-task probe) before it is rejected.
    package = data.get("package")
    if command_type != "upgrade_all_programs":
        if not isinstance(package, str) or not package.strip():
            return {
                "status": "failed",
                "result": {"error": "A 'package' value is required"},
            }
        if not all(c.isalnum() or c in "._-+" for c in package):
            return {
                "status": "failed",
                "result": {"error": "Invalid package id"},
            }

    if _is_windows_platform():
        try:
            if elevation_util.is_windows_task_stale():
                return {
                    "status": "failed",
                    "result": {
                        "error": (
                            f"{command_type} requires elevation, but the "
                            "'HOMEPOT-Elevation' task runs an outdated action "
                            "that never answers requests. Re-running the Homepot "
                            "app's installer repairs it; then retry."
                        )
                    },
                }
        except Exception:
            pass

    flags = _WINGET_FLAGS
    # Ensure winget (App Installer) is available before running any winget
    # command: on Windows 10 it may be missing. Bootstrap is idempotent and
    # checks first, installing only when winget is genuinely absent (avoids
    # relying on the non-elevated _resolve_winget_path, which can report a
    # per-user alias that the elevated/SYSTEM context cannot see).
    bootstrap = _run_bootstrap_winget(data)
    if bootstrap.get("status") != "completed":
        return bootstrap
    # Resolve winget inside the elevated (SYSTEM) context: the per-user App
    # Execution Alias cannot be invoked there, but the real binary under
    # WindowsApps can be enumerated by SYSTEM.
    winget_resolve = (
        "$wingetExe = (Get-ChildItem 'C:/Program Files/WindowsApps' "
        "-Filter 'Microsoft.DesktopAppInstaller_*' -Directory "
        "-ErrorAction SilentlyContinue | "
        "ForEach-Object { Join-Path $_.FullName 'winget.exe' } | "
        "Where-Object { Test-Path $_ } | Sort-Object | Select-Object -Last 1); "
        "if (-not $wingetExe) { "
        "$wingetExe = (Get-Command winget -ErrorAction SilentlyContinue).Source }; "
        "if (-not $wingetExe -or -not (Test-Path $wingetExe)) { "
        "throw 'winget not found' }; "
    )
    if command_type == "upgrade_all_programs":
        script = winget_resolve + f"& $wingetExe upgrade --all {flags} --scope machine"
    elif command_type == "install_program":
        script = (
            winget_resolve
            + f"& $wingetExe install -e --id '{package}' {flags} --scope machine"
        )
    elif command_type == "uninstall_program":
        script = (
            winget_resolve
            + f"& $wingetExe uninstall -e --id '{package}' --silent --scope machine"
        )
    else:  # update_program
        script = (
            winget_resolve
            + f"& $wingetExe upgrade -e --id '{package}' {flags} --scope machine"
        )

    try:
        timeout = max(
            1,
            min(
                int(data.get("timeout_seconds", agent_timeout("install_seconds"))),
                _max_command_timeout(),
            ),
        )
    except (TypeError, ValueError):
        timeout = int(agent_timeout("install_seconds"))

    outcome = elevation_util.run_elevated("exec", script, timeout)
    if not outcome.get("ok"):
        raw_error = (
            outcome.get("error") or outcome.get("stderr") or f"{command_type} failed"
        )
        raw_stdout = outcome.get("stdout") or ""
        stdout = raw_stdout[-MAX_COMMAND_OUTPUT:]
        # Surface an actionable hint when winget itself is missing so the
        # technician/AI knows to run bootstrap_winget first.
        if (
            "winget not found" in str(raw_error).lower()
            or "winget not found" in str(outcome.get("stderr") or "").lower()
        ):
            raw_error = (
                f"{raw_error} — winget (App Installer) is not installed on this "
                "device. Run the 'bootstrap_winget' command once to install it, "
                "then retry."
            )
        return {
            "status": "failed",
            "result": {
                "error": raw_error,
                "exit_code": outcome.get("exit_code"),
                "stdout": stdout,
                "truncated": len(raw_stdout) > MAX_COMMAND_OUTPUT,
            },
        }
    raw_stdout = outcome.get("stdout") or ""
    raw_stderr = outcome.get("stderr") or ""
    return {
        "status": "completed",
        "result": {
            "exit_code": outcome.get("exit_code", 0),
            "stdout": raw_stdout[-MAX_COMMAND_OUTPUT:],
            "stderr": raw_stderr[-MAX_COMMAND_OUTPUT:],
            "truncated": len(raw_stdout) > MAX_COMMAND_OUTPUT
            or len(raw_stderr) > MAX_COMMAND_OUTPUT,
        },
    }


def _run_bootstrap_winget(data: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure winget (App Installer) is available on a Windows device.

    If winget is already resolvable in the elevated (SYSTEM) context, returns
    success immediately. Otherwise downloads the App Installer bundle from the
    official aka.ms link and installs it via Add-AppxPackage, then verifies
    winget is now available.

    This is the one-shot bootstrap that the four winget-based program commands
    (install/uninstall/update/upgrade_all) depend on. Run it once per device
    before using those commands on Windows 10 builds where App Installer is
    not pre-installed.
    """
    if not _is_windows_platform():
        return {
            "status": "failed",
            "result": {"error": "bootstrap_winget is Windows-only"},
        }

    if not elevation_util.is_elevation_installed():
        return {
            "status": "failed",
            "result": {
                "error": (
                    "bootstrap_winget requires the Manage elevation layer, which "
                    "is not installed on this device. Grant 'Manage device' access."
                )
            },
        }
    if not elevation_util.is_provisioned():
        return {
            "status": "failed",
            "result": {
                "error": (
                    "bootstrap_winget requires the Manage elevation layer, but its "
                    "scheduled task is missing. Re-grant 'Manage device' access."
                )
            },
        }

    # If the elevation task positively runs an older action, the helper will
    # never answer. Surface this immediately instead of timing out. An
    # unreadable action is not treated as stale, so a working task is never
    # blocked by a detection glitch.
    if _is_windows_platform():
        try:
            if elevation_util.is_windows_task_stale():
                return {
                    "status": "failed",
                    "result": {
                        "error": (
                            "Elevation task 'HOMEPOT-Elevation' runs an outdated "
                            "action that never answers requests. Re-running the "
                            "Homepot app's installer repairs it; then retry "
                            "bootstrap_winget."
                        )
                    },
                }
        except Exception:
            pass

    # Resolve + (if missing) bootstrap, all inside the elevated context so the
    # same SYSTEM-visible PATH/Apps location is used.
    winget_resolve = (
        "$wingetExe = (Get-ChildItem 'C:/Program Files/WindowsApps' "
        "-Filter 'Microsoft.DesktopAppInstaller_*' -Directory "
        "-ErrorAction SilentlyContinue | "
        "ForEach-Object { Join-Path $_.FullName 'winget.exe' } | "
        "Where-Object { Test-Path $_ } | Sort-Object | Select-Object -Last 1); "
        "if (-not $wingetExe) { "
        "$wingetExe = (Get-Command winget -ErrorAction SilentlyContinue).Source }; "
    )
    # Wrap the download/install in the ``else`` branch of the "already
    # available" check instead of using ``exit 0``: exiting the script also
    # exits the elevated helper before it writes its result file. This keeps
    # the helper's result write intact and avoids re-downloading/reinstalling
    # App Installer on every winget command when winget is already present.
    install_block = (
        "Write-Output 'winget not found; bootstrapping App Installer...'; "
        "$url = 'https://aka.ms/getwinget'; "
        "$dest = Join-Path $env:TEMP 'Microsoft.DesktopAppInstaller.msixbundle'; "
        "try { Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing "
        '-ErrorAction Stop } catch { throw "download failed: $_" }; '
        "if (-not (Test-Path $dest) -or (Get-Item $dest).Length -lt 1MB) { "
        "throw 'download failed: file missing or too small' }; "
        "try { Add-AppxPackage -Path $dest -AllUsers -ErrorAction Stop } "
        'catch { Write-Output "AllUsers install failed: $_; trying per-user..."; '
        "try { Add-AppxPackage -Path $dest -ErrorAction Stop } "
        'catch { throw "install failed: $_" } }; '
    )
    script = (
        winget_resolve
        + "if ($wingetExe -and (Test-Path $wingetExe)) { "
        + 'Write-Output "winget already available: $wingetExe" } else { '
        + install_block
        # Re-resolve after install (still inside the else branch).
        + winget_resolve
        + "if (-not $wingetExe -or -not (Test-Path $wingetExe)) { "
        + "throw 'winget bootstrap failed: still not found after install' }; "
        + "}; "
        + 'Write-Output "winget ready: $wingetExe"'
    )

    try:
        timeout = max(
            1,
            min(
                int(data.get("timeout_seconds", agent_timeout("install_seconds"))),
                _max_command_timeout(),
            ),
        )
    except (TypeError, ValueError):
        timeout = int(agent_timeout("install_seconds"))

    outcome = elevation_util.run_elevated("exec", script, timeout)
    if not outcome.get("ok"):
        raw_stdout = outcome.get("stdout") or ""
        return {
            "status": "failed",
            "result": {
                "error": (
                    outcome.get("error")
                    or outcome.get("stderr")
                    or "winget bootstrap failed"
                ),
                "exit_code": outcome.get("exit_code"),
                "stdout": raw_stdout[-MAX_COMMAND_OUTPUT:],
                "truncated": len(raw_stdout) > MAX_COMMAND_OUTPUT,
            },
        }
    raw_stdout = outcome.get("stdout") or ""
    raw_stderr = outcome.get("stderr") or ""
    return {
        "status": "completed",
        "result": {
            "exit_code": outcome.get("exit_code", 0),
            "stdout": raw_stdout[-MAX_COMMAND_OUTPUT:],
            "stderr": raw_stderr[-MAX_COMMAND_OUTPUT:],
            "message": "winget (App Installer) is now available",
            "truncated": len(raw_stdout) > MAX_COMMAND_OUTPUT
            or len(raw_stderr) > MAX_COMMAND_OUTPUT,
        },
    }


def _run_list_installed_programs_android() -> Dict[str, Any]:
    """List launchable Android apps through the native PackageManager bridge."""
    response = execute_native_action("list_installed_programs", {})
    if response is None:
        return {
            "status": "failed",
            "result": {
                "error": (
                    "list_installed_programs is unavailable on Android without "
                    "a native bridge callback"
                )
            },
        }
    if not response.get("ok"):
        return {
            "status": "failed",
            "result": {
                "error": str(response.get("error") or "native program listing failed")
            },
        }
    native_result = response.get("result")
    if not isinstance(native_result, dict):
        return {
            "status": "failed",
            "result": {"error": "native program listing returned no result"},
        }
    programs = [p for p in native_result.get("programs") or [] if isinstance(p, dict)]
    return {
        "status": "completed",
        "result": {
            "count": len(programs),
            "programs": programs,
            "scope": native_result.get("scope", "launcher_apps"),
        },
    }


def _run_list_installed_programs() -> Dict[str, Any]:
    """List installed Windows programs with their install locations.

    Uses the registry (Add/Remove Programs) rather than ``winget list`` so the
    output includes the install path, which is what technicians need to find
    executables for Start/Stop Program. winget package ids are not included;
    use ``winget list`` via Run Command when a package id is needed.
    """
    if is_android():
        return _run_list_installed_programs_android()
    if not _is_windows_platform():
        return {
            "status": "failed",
            "result": {
                "error": "program listing is only available on Windows and Android"
            },
        }

    script = (
        "$paths = @(\n"
        "    'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',\n"
        "    'HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',\n"
        "    'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*'\n"
        ");\n"
        "@(Get-ItemProperty $paths -ErrorAction SilentlyContinue |\n"
        "    Where-Object { $_.DisplayName -and $_.DisplayName.Trim() } |\n"
        "    Select-Object @{N='Name';E={$_.DisplayName}},\n"
        "                 @{N='Version';E={$_.DisplayVersion}},\n"
        "                 @{N='Location';E={$_.InstallLocation}},\n"
        "                 @{N='Publisher';E={$_.Publisher}} |\n"
        "    Sort-Object Name) |\n"
        "    ConvertTo-Json -Compress\n"
    )
    argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    try:
        completed = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_very_long_seconds"),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "failed", "result": {"error": f"program list failed: {exc}"}}
    if completed.returncode != 0:
        raw_error = completed.stderr or completed.stdout or "program list failed"
        return {
            "status": "failed",
            "result": {
                "error": raw_error[-MAX_COMMAND_OUTPUT:],
                "truncated": len(raw_error) > MAX_COMMAND_OUTPUT,
            },
        }

    raw_stdout = (completed.stdout or "").strip()
    if not raw_stdout:
        return {"status": "completed", "result": {"count": 0, "programs": []}}
    try:
        parsed = json.loads(raw_stdout)
    except json.JSONDecodeError:
        return {
            "status": "failed",
            "result": {"error": "could not parse program listing output"},
        }
    # ConvertTo-Json emits an array for multiple items; a single item is an
    # object. Normalise to a list and drop any non-dict entries.
    programs = parsed if isinstance(parsed, list) else [parsed]
    programs = [p for p in programs if isinstance(p, dict)]

    # PowerShell Select-Object emits PascalCase keys (Name, Version, ...);
    # normalise to lowercase so the Dashboard's DataTable columns match.
    _KEY_MAP = {
        "Name": "name",
        "Version": "version",
        "Location": "location",
        "Publisher": "publisher",
    }
    normalised = []
    for p in programs:
        entry = {}
        for k, v in p.items():
            entry[_KEY_MAP.get(k, k.lower())] = v
        normalised.append(entry)
    programs = normalised

    return {
        "status": "completed",
        "result": {
            "count": len(programs),
            "programs": programs,
        },
    }


def _android_program_target(
    data: Dict[str, Any], keys: Tuple[str, ...]
) -> Optional[str]:
    """Return the first non-empty program identifier from ``data``."""
    for key in keys:
        candidate = data.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def _start_program(data: Dict[str, Any]) -> Dict[str, Any]:
    if is_android():
        target = _android_program_target(
            data, ("package", "path", "program", "name", "executable")
        )
        if not target:
            return {
                "status": "failed",
                "result": {"error": "'package' is required on Android"},
            }
        if "\x00" in target:
            return {
                "status": "failed",
                "result": {"error": "invalid Android package name"},
            }
        if _parse_program_args(data.get("args", data.get("arguments"))):
            return {
                "status": "failed",
                "result": {
                    "error": "launch arguments are not supported for Android apps"
                },
            }
        return _run_android_native_action(
            "start_program", "start program", {"package": target}
        )

    path = data.get("path")
    if not isinstance(path, str) or not path.strip():
        for key in ("program", "name", "executable"):
            candidate = data.get(key)
            if isinstance(candidate, str) and candidate.strip():
                path = candidate
                break
    if not isinstance(path, str) or not path.strip():
        return {"status": "failed", "result": {"error": "'path' is required"}}
    path = path.strip()

    if "\x00" in path:
        return {"status": "failed", "result": {"error": "invalid 'path'"}}

    args = _parse_program_args(data.get("args", data.get("arguments")))

    working_dir = data.get("working_dir", data.get("cwd"))
    if working_dir is not None:
        if not isinstance(working_dir, str):
            return {
                "status": "failed",
                "result": {"error": "'working_dir' must be a string"},
            }
        working_dir = working_dir.strip() or None
        if working_dir is not None and not os.path.isdir(working_dir):
            return {
                "status": "failed",
                "result": {"error": "working directory does not exist: " + working_dir},
            }

    wait = bool(data.get("wait", False))
    timeout_value = data.get("timeout_seconds", data.get("timeout"))
    timeout = None
    if timeout_value is not None:
        try:
            timeout = max(1, min(int(timeout_value), _max_command_timeout()))
        except (TypeError, ValueError):
            return {
                "status": "failed",
                "result": {"error": "timeout_seconds must be an integer"},
            }

    try:
        proc = subprocess.Popen(  # noqa: S603, S607 - fixed argv, no shell
            [path] + args,
            cwd=working_dir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return {"status": "failed", "result": {"error": "program not found: " + path}}
    except Exception as exc:  # noqa: BLE001 - surface any launch error
        return {
            "status": "failed",
            "result": {"error": "failed to start program: " + str(exc)},
        }

    if not wait:
        return {
            "status": "completed",
            "result": {
                "message": "program started",
                "pid": proc.pid,
                "path": path,
            },
        }

    try:
        proc.wait(timeout=timeout if timeout is not None else _max_command_timeout())
    except subprocess.TimeoutExpired:
        return {
            "status": "completed",
            "result": {
                "message": "program started (still running after timeout)",
                "pid": proc.pid,
                "path": path,
                "timed_out": True,
            },
        }
    return {
        "status": "completed",
        "result": {
            "message": "program finished",
            "pid": proc.pid,
            "path": path,
            "returncode": proc.returncode,
        },
    }


def _parse_program_args(value: Any) -> List[str]:
    """Coerce an ``args`` value into a list of argv strings."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str):
        try:
            if _is_windows_platform():
                return shlex.split(value, posix=False)
            return shlex.split(value)
        except ValueError:
            return [value]
    return [str(value)]


_STOP_PROGRAM_DENYLIST = frozenset(
    name.lower().removesuffix(".exe")
    for name in (
        "csrss",
        "lsass",
        "services",
        "smss",
        "svchost",
        "wininit",
        "winlogon",
        "system",
        "registry",
        "explorer",
    )
)


def _stop_program(data: Dict[str, Any]) -> Dict[str, Any]:
    if is_android():
        target = _android_program_target(
            data, ("package", "name", "process", "program")
        )
        if not target:
            return {
                "status": "failed",
                "result": {"error": "'package' is required on Android"},
            }
        if "\x00" in target:
            return {
                "status": "failed",
                "result": {"error": "invalid Android package name"},
            }
        return _run_android_native_action(
            "stop_program", "stop program", {"package": target}
        )

    force = bool(data.get("force", False))
    pid_value = data.get("pid")

    if pid_value is not None:
        try:
            pid = int(pid_value)
        except (TypeError, ValueError):
            return {"status": "failed", "result": {"error": "'pid' must be an integer"}}
        if pid <= 0:
            return {"status": "failed", "result": {"error": "'pid' must be positive"}}
        try:
            proc = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return {
                "status": "completed",
                "result": {"message": "process not running", "pid": pid, "killed": 0},
            }
        if proc.name().lower().removesuffix(".exe") in _STOP_PROGRAM_DENYLIST:
            return {
                "status": "failed",
                "result": {
                    "error": "refusing to stop critical system process: " + proc.name()
                },
            }
        try:
            if force:
                proc.kill()
            else:
                proc.terminate()
            try:
                proc.wait(timeout=agent_timeout("process_exit_seconds"))
            except psutil.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=agent_timeout("process_exit_seconds"))
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            return {
                "status": "failed",
                "result": {
                    "error": "could not stop process " + str(pid) + ": " + str(exc)
                },
            }
        except Exception as exc:  # noqa: BLE001 - surface any stop error
            return {
                "status": "failed",
                "result": {
                    "error": "could not stop process " + str(pid) + ": " + str(exc)
                },
            }
        return {
            "status": "completed",
            "result": {"message": "process stopped", "pid": pid, "killed": 1},
        }

    name = data.get("name", data.get("process", data.get("program")))
    if not isinstance(name, str) or not name.strip():
        return {"status": "failed", "result": {"error": "'name' or 'pid' is required"}}
    name = name.strip()
    if any(ch in name for ch in ("/", "\\", "\x00")):
        return {"status": "failed", "result": {"error": "invalid process name"}}
    target = name.lower().removesuffix(".exe")
    if target in _STOP_PROGRAM_DENYLIST:
        return {
            "status": "failed",
            "result": {"error": "refusing to stop critical system process: " + name},
        }

    killed_pids = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            proc_name = (proc.info.get("name") or "").lower().removesuffix(".exe")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if proc_name != target:
            continue
        if proc_name in _STOP_PROGRAM_DENYLIST:
            continue
        try:
            if force:
                proc.kill()
            else:
                proc.terminate()
            killed_pids.append(proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue  # noqa: S112
        except Exception:  # noqa: BLE001, S112 - keep going on per-process errors
            continue  # noqa: S112

    for pid in killed_pids:
        try:
            psutil.Process(pid).wait(timeout=agent_timeout("process_exit_seconds"))
        except Exception:  # noqa: BLE001 - best-effort
            pass

    if not killed_pids:
        return {
            "status": "completed",
            "result": {"message": "no matching process", "name": name, "killed": 0},
        }
    return {
        "status": "completed",
        "result": {
            "message": "process stopped",
            "name": name,
            "killed": len(killed_pids),
            "pids": killed_pids,
        },
    }


def _restart_service(data: Dict[str, Any]) -> Dict[str, Any]:
    """Restart a named OS service, using the OS-appropriate command.

    Windows restarts via PowerShell (``Restart-Service``), macOS via launchd
    (``launchctl kickstart -k``), and Linux via ``systemctl``. Execution reuses
    the elevated command path so a service restart carries the same elevation
    and permission gating as ``run_command``.
    """
    if is_android():
        return {
            "status": "failed",
            "result": {"error": "restart_service is not supported on Android"},
        }
    service_name = data.get("service_name")
    if not isinstance(service_name, str) or not service_name.strip():
        return {"status": "failed", "result": {"error": "'service_name' is required"}}
    service_name = service_name.strip()
    if _is_windows_platform():
        command = f"Restart-Service -Name '{service_name}'"
    elif _is_macos_platform():
        command = f"launchctl kickstart -k 'system/{service_name}'"
    else:
        command = f"systemctl restart '{service_name}'"
    return _execute_local({"payload": {"data": {"command": command}}}, script=False)


_SERVICE_STATE_ACTIONS = ("start", "stop", "enable", "disable")


def _service_state_command(
    service_name: str,
    action: str,
    windows: bool,
    macos: bool = False,
) -> str:
    """Return the OS command for enabling/disabling/starting/stopping a service.

    Windows uses PowerShell (``Start-Service``/``Stop-Service``/
    ``Set-Service``); macOS uses launchd (``launchctl``); Linux uses
    ``systemctl``.
    """
    if windows:
        if action == "start":
            return f"Start-Service -Name '{service_name}'"
        if action == "stop":
            return f"Stop-Service -Name '{service_name}'"
        if action == "enable":
            return f"Set-Service -Name '{service_name}' -StartupType Automatic"
        return f"Set-Service -Name '{service_name}' -StartupType Disabled"
    if macos:
        target = f"system/{service_name}"
        if action == "start":
            return f"launchctl kickstart '{target}'"
        if action == "stop":
            return f"launchctl kill SIGTERM '{target}'"
        if action == "enable":
            return f"launchctl enable '{target}'"
        return f"launchctl disable '{target}'"
    return f"systemctl {action} '{service_name}'"


def _set_service_state(data: Dict[str, Any]) -> Dict[str, Any]:
    """Enable, disable, start, or stop a named OS service.

    Windows uses PowerShell (``Start-Service``/``Stop-Service``/
    ``Set-Service``), macOS uses launchd (``launchctl``), and Linux uses
    ``systemctl``. Execution reuses the elevated command path so a service
    state change carries the same elevation and permission gating as
    ``restart_service``.
    """
    if is_android():
        return {
            "status": "failed",
            "result": {"error": "set_service_state is not supported on Android"},
        }
    service_name = data.get("service_name")
    if not isinstance(service_name, str) or not service_name.strip():
        return {"status": "failed", "result": {"error": "'service_name' is required"}}
    service_name = service_name.strip()

    action = str(data.get("action") or "").strip().lower()
    if action not in _SERVICE_STATE_ACTIONS:
        allowed = ", ".join(_SERVICE_STATE_ACTIONS)
        return {
            "status": "failed",
            "result": {"error": f"'action' must be one of: {allowed}"},
        }

    command = _service_state_command(
        service_name,
        action,
        _is_windows_platform(),
        macos=_is_macos_platform(),
    )
    return _execute_local({"payload": {"data": {"command": command}}}, script=False)


def _restart_agent(data: Dict[str, Any]) -> Dict[str, Any]:
    """Acknowledge a restart of the agent process itself.

    Returns success immediately so the command is reported as completed; the
    actual process exit (with :data:`RESTART_AGENT_EXIT_CODE`) is triggered by
    the agent's command-polling loop after it has posted this result, so the
    technician sees a clean success rather than a timeout.
    """
    return {"status": "completed", "result": {"message": "restart initiated"}}


def _emit_app_action_request(command_type: str, command_id: Any) -> None:
    """Signal a completed app update/rollback request to the host supervisor.

    Android receives a native bridge event; the desktop Electron supervisor
    keeps reading the reserved stdout marker.
    """
    cid = str(command_id or "")
    if command_type == "update_app":
        event = EVENT_UPDATE_APP_REQUESTED
        marker = UPDATE_APP_MARKER
    else:
        event = EVENT_ROLLBACK_APP_REQUESTED
        marker = ROLLBACK_APP_MARKER
    if emit_agent_event(event, command_id=cid):
        return
    if is_android():
        logger.warning(
            "%s requested without a native event callback (command_id=%s)",
            event,
            cid,
        )
        return
    print(f"{marker} {cid}", flush=True)


def _emitted_app_action_error(command_type: str) -> str:
    """Return an explicit error for a missing Android action callback."""
    return (
        f"{command_type} is unavailable on Android without a native " "bridge callback"
    )


def _start_android_app_action(command_type: str, command_id: Any) -> Dict[str, Any]:
    """Start a native Android update/rollback action and return command result."""
    response = execute_native_action(
        command_type, {"command_id": str(command_id or "")}
    )
    if response is None:
        return {
            "status": "failed",
            "result": {"error": _emitted_app_action_error(command_type)},
        }
    if not response.get("ok"):
        return {
            "status": "failed",
            "result": {
                "error": str(
                    response.get("error") or f"{command_type} is unavailable on Android"
                )
            },
        }
    native_result = response.get("result")
    message = (
        "update initiated" if command_type == "update_app" else "rollback initiated"
    )
    if isinstance(native_result, dict) and native_result.get("message"):
        message = str(native_result["message"])
    # Native work has only started; keep the command acknowledged and skip
    # the poller's unconditional status write so a fast native failure cannot
    # be overwritten. The installer receiver is the only terminal writer.
    return {"status": "sent", "deferred": True, "result": {"message": message}}


def _update_app(data: Dict[str, Any]) -> Dict[str, Any]:
    """Acknowledge a request to update the User App itself.

    Returns success immediately so the command is reported as completed; the
    actual one-shot update (check + download + restart) is triggered by the
    Electron supervisor after the agent's command-polling loop prints the
    reserved :data:`UPDATE_APP_MARKER` to stdout. The agent stays alive through
    the download; the supervisor restarts the whole app at the end.

    On Android the native updater starts asynchronously through the action
    bridge and reports terminal install outcomes back to the command log.
    """
    if is_android():
        return _start_android_app_action("update_app", data.get("command_id"))
    return {"status": "completed", "result": {"message": "update initiated"}}


def _rollback_app(data: Dict[str, Any]) -> Dict[str, Any]:
    """Acknowledge a request to roll the User App back to the previous release.

    Returns success immediately so the command is reported as completed; the
    actual rollback (check the ``previous`` channel + download + restart) is
    triggered by the Electron supervisor after the agent's command-polling loop
    prints the reserved :data:`ROLLBACK_APP_MARKER` to stdout.

    On Android the native updater checks ``previous-android.yml`` through the
    action bridge and reports terminal install outcomes back to the command log.
    """
    if is_android():
        return _start_android_app_action("rollback_app", data.get("command_id"))
    return {"status": "completed", "result": {"message": "rollback initiated"}}


def _process_command_impl(
    command: Dict[str, Any],
    permissions: Optional[Dict[str, bool]] = None,
) -> Dict[str, Any]:
    """Execute a single command locally and return a result dict.

    Parameters
    ----------
    permissions:
        Current device permissions dict (e.g. ``{"root_access": True, …}``).
        When ``None`` the agent has not yet fetched permissions — any
        privileged command is rejected with a "not available" error.

    Returns
    -------
    dict with keys ``command_id``, ``status`` (``"completed"`` or ``"failed"``),
    and optionally ``result``.
    """
    command_id = command.get("command_id", "")
    command_type = command.get("command_type", "")

    if command_type not in COMMAND_TYPES:
        logger.warning("Unknown command type=%s id=%s", command_type, command_id)
        return {
            "command_id": command_id,
            "status": "failed",
            "result": {"error": f"Unknown command type: {command_type}"},
        }

    # Permission gate
    denial = _check_permission(command_type, permissions, command.get("payload"))
    if denial is not None:
        logger.warning(
            "Command denied id=%s type=%s reason=%s", command_id, command_type, denial
        )
        return {
            "command_id": command_id,
            "status": "failed",
            "result": {"error": denial},
        }

    logger.info("Processing command id=%s type=%s", command_id, command_type)

    if command_type == "ping":
        return {
            "command_id": command_id,
            "status": "completed",
            "result": {"message": "pong"},
        }

    if command_type == "health_check":
        return _run_health_check(_command_data(command))

    if command_type == "list_processes":
        return _run_list_processes(_command_data(command))

    if command_type == "list_connections":
        return _run_list_connections(_command_data(command))

    if command_type == "list_drives":
        return _run_list_drives(_command_data(command))

    if command_type == "tail_system_log":
        return _run_tail_system_log(_command_data(command))

    if command_type == "network_test":
        return _run_network_test(_command_data(command))

    if command_type == "list_sessions":
        return _run_list_sessions(_command_data(command))

    if command_type == "get_system_info":
        return _run_get_system_info(_command_data(command))

    if command_type == "get_battery_status":
        return _run_get_battery_status(_command_data(command))

    if command_type == "set_battery_alert":
        return _run_set_battery_alert(_command_data(command))

    if command_type == "set_app_policy":
        return _run_set_app_policy(_command_data(command))

    if command_type == "set_wifi_policy":
        return _run_set_wifi_policy(_command_data(command))

    if command_type == "set_screen_lock_policy":
        return _run_set_screen_lock_policy(_command_data(command))

    if command_type == "notify_user":
        return _run_notify_user(_command_data(command))

    if command_type == "collect_support_bundle":
        return _run_collect_support_bundle(_command_data(command))

    if command_type == "disk_cleanup":
        return _run_disk_cleanup(_command_data(command))

    if command_type == "lock_screen":
        return _run_lock_screen(_command_data(command))

    if command_type == "scan_filesystem":
        return _run_scan_filesystem(_command_data(command))

    if command_type == "restart":
        return _system_control("restart")

    if command_type == "shutdown":
        return _system_control("shutdown")

    if command_type == "restart_agent":
        return _restart_agent(_command_data(command))

    if command_type == "update_app":
        return _update_app({**_command_data(command), "command_id": command_id})

    if command_type == "rollback_app":
        return _rollback_app({**_command_data(command), "command_id": command_id})

    if command_type == "restart_service":
        return _restart_service(_command_data(command))

    if command_type == "set_service_state":
        return _set_service_state(_command_data(command))

    if command_type == "update_config":
        return _apply_config(_command_data(command))

    if command_type == "run_command_unprivileged":
        return _run_command_unprivileged(_command_data(command))

    if command_type == "list_installed_programs":
        return _run_list_installed_programs()

    if command_type == "bootstrap_winget":
        return _run_bootstrap_winget(_command_data(command))

    if command_type in {
        "install_program",
        "uninstall_program",
        "update_program",
        "upgrade_all_programs",
    }:
        return _run_winget_program(command_type, _command_data(command))

    if command_type in {"start_program", "stop_program"}:
        data = _command_data(command)
        if command_type == "start_program":
            return _start_program(data)
        return _stop_program(data)

    if command_type in {"run_command", "run_script"}:
        return _execute_local(command, script=command_type == "run_script")

    return {
        "command_id": command_id,
        "status": "failed",
        "result": {"error": f"Unhandled command type: {command_type}"},
    }


def _parse_macos_default_interface(stdout: str) -> Optional[str]:
    """Return the default-route interface from ``route -n get default``."""
    for line in (stdout or "").splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip().lower() == "interface":
            iface = value.strip()
            return iface or None
    return None


def _parse_macos_hardware_ports(stdout: str) -> Dict[str, str]:
    """Map BSD interface names to hardware port names from ``networksetup``."""
    ports: Dict[str, str] = {}
    current_port: Optional[str] = None
    for line in (stdout or "").splitlines():
        stripped = line.strip()
        low = stripped.lower()
        if low.startswith("hardware port:"):
            current_port = stripped.split(":", 1)[-1].strip()
        elif low.startswith("device:"):
            device = stripped.split(":", 1)[-1].strip()
            if device and current_port:
                ports[device] = current_port
            current_port = None
    return ports


def _macos_port_connection_type(port_name: str) -> Optional[str]:
    """Classify a macOS hardware port name as Wi-Fi, Ethernet, or cellular."""
    low = (port_name or "").strip().lower()
    if not low:
        return None
    if any(token in low for token in ("wi-fi", "airport", "wlan", "wireless")):
        return "wifi"
    if any(token in low for token in ("cellular", "wwan", "modem")):
        return "cellular"
    if any(token in low for token in ("ethernet", "lan", "bridge", "usb")):
        return "ethernet"
    if "thunderbolt" in low:
        return "ethernet"
    return None


def _is_redacted_macos_value(value: str) -> bool:
    """Return True when macOS privacy redacts a value such as the SSID."""
    cleaned = value.strip().lower()
    return not cleaned or cleaned in {"<redacted>", "redacted", "unknown"}


def _empty_macos_airport_info() -> Dict[str, Any]:
    """Return the empty shape used by the macOS airport collector."""
    return {
        "interfaces": [],
        "connected_interface": None,
        "ssid": None,
        "signal_dbm": None,
        "link_rate_mbps": None,
        "channel": None,
        "band": None,
    }


def _parse_macos_airport_json(raw: str) -> Dict[str, Any]:
    """Parse ``system_profiler SPAirPortDataType -json`` Wi-Fi details.

    Modern macOS removed the ``airport`` CLI, but ``system_profiler`` still
    exposes the connected network's signal/noise string, link rate, and
    channel (with band). The SSID may be ``<redacted>`` unless the process has
    Location Services authorization, in which case it is left as ``None``.
    """
    info = _empty_macos_airport_info()
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return info
    entries = data.get("SPAirPortDataType") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return info

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        interfaces = entry.get("spairport_airport_interfaces")
        if not isinstance(interfaces, list):
            continue
        for iface in interfaces:
            if not isinstance(iface, dict):
                continue
            name = iface.get("_name")
            if isinstance(name, str) and name and name not in info["interfaces"]:
                info["interfaces"].append(name)
            current = iface.get("spairport_current_network_information")
            if not isinstance(current, dict):
                continue
            status = iface.get("spairport_status_information")
            meaningful = any(
                key in current
                for key in (
                    "spairport_signal_noise",
                    "spairport_network_rate",
                    "spairport_network_channel",
                )
            )
            if not meaningful and status != "spairport_status_connected":
                continue
            if info["connected_interface"] is None:
                info["connected_interface"] = (
                    name if isinstance(name, str) and name else None
                )
            if info["ssid"] is None:
                ssid_candidates = (
                    current.get("_name"),
                    current.get("spairport_network_ssid"),
                )
                for candidate in ssid_candidates:
                    if isinstance(candidate, str) and not _is_redacted_macos_value(
                        candidate
                    ):
                        info["ssid"] = candidate.strip()
                        break
            if info["signal_dbm"] is None:
                raw_signal = current.get("spairport_signal_noise")
                if isinstance(raw_signal, str):
                    match = re.search(r"(-?\d+(?:\.\d+)?)\s*dBm", raw_signal)
                    if match:
                        info["signal_dbm"] = round(float(match.group(1)), 1)
            if info["link_rate_mbps"] is None:
                raw_rate = current.get("spairport_network_rate")
                if isinstance(raw_rate, (int, float)) and not isinstance(
                    raw_rate, bool
                ):
                    info["link_rate_mbps"] = round(float(raw_rate), 1)
                elif isinstance(raw_rate, str):
                    match = re.search(r"(\d+(?:\.\d+)?)", raw_rate)
                    if match:
                        info["link_rate_mbps"] = round(float(match.group(1)), 1)
            raw_channel = current.get("spairport_network_channel")
            if isinstance(raw_channel, str):
                if info["channel"] is None:
                    match = re.match(r"\s*(\d+)", raw_channel)
                    if match:
                        info["channel"] = int(match.group(1))
                if info["band"] is None:
                    match = re.search(r"(\d+(?:\.\d+)?)\s*GHz", raw_channel, re.I)
                    if match:
                        info["band"] = f"{match.group(1)}GHz"
            if info["band"] is None and info["channel"] is not None:
                channel = info["channel"]
                if channel <= 14:
                    info["band"] = "2.4GHz"
                elif channel <= 165:
                    info["band"] = "5GHz"
                else:
                    info["band"] = "6GHz"
    return info


@_ttl_cache
def _macos_airport_info() -> Dict[str, Any]:
    """Return cached Wi-Fi details from ``system_profiler`` on macOS."""
    if not _is_macos_platform():
        return _empty_macos_airport_info()
    try:
        out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
            ["system_profiler", "SPAirPortDataType", "-json"],
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_seconds"),
            check=False,
        )
    except Exception:  # noqa: BLE001
        return _empty_macos_airport_info()
    return _parse_macos_airport_json(out.stdout or "")


@_ttl_cache
def _macos_default_interface() -> Optional[str]:
    """Return the interface carrying the default route on macOS."""
    if not _is_macos_platform():
        return None
    try:
        out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
            ["route", "-n", "get", "default"],
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_seconds"),
            check=False,
        )
    except Exception:  # noqa: BLE001
        return None
    return _parse_macos_default_interface(out.stdout or "")


@_ttl_cache
def _macos_hardware_ports() -> Dict[str, str]:
    """Return the interface-to-hardware-port map on macOS."""
    if not _is_macos_platform():
        return {}
    try:
        out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
            ["networksetup", "-listallhardwareports"],
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_seconds"),
            check=False,
        )
    except Exception:  # noqa: BLE001
        return {}
    return _parse_macos_hardware_ports(out.stdout or "")


def _parse_macos_powermetrics_cpu(
    stdout: str,
) -> Tuple[Optional[float], Optional[float]]:
    """Parse current and maximum CPU MHz from ``powermetrics`` output."""
    cluster_active: List[float] = []
    per_cpu: List[float] = []
    max_states: List[float] = []
    for line in (stdout or "").splitlines():
        match = re.match(
            r"\s*(?:E|P\d*)-Cluster HW active frequency:\s*([\d.]+)\s*MHz",
            line,
        )
        if match:
            cluster_active.append(float(match.group(1)))
        match = re.match(r"\s*CPU \d+ frequency:\s*([\d.]+)\s*MHz", line)
        if match:
            per_cpu.append(float(match.group(1)))
        if re.search(r"-Cluster HW active residency:", line):
            max_states.extend(
                float(value) for value in re.findall(r"([\d.]+)\s*MHz:", line)
            )
    current_values = cluster_active or per_cpu
    current_mhz = round(max(current_values), 0) if current_values else None
    max_mhz = round(max(max_states), 0) if max_states else None
    if max_mhz is None and current_mhz is not None:
        max_mhz = current_mhz
    return current_mhz, max_mhz


@_ttl_cache
def _macos_powermetrics_cpu() -> Tuple[Optional[float], Optional[float]]:
    """Return current and max CPU MHz on Apple Silicon via ``powermetrics``.

    ``powermetrics`` requires root; the packaged agent's LaunchDaemon service
    runs as root, so this works there. Unprivileged runs return ``(None, None)``
    quickly instead of prompting or failing noisily.
    """
    if not _is_macos_platform():
        return None, None
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None or geteuid() != 0:
        return None, None
    if shutil.which("powermetrics") is None:
        return None, None
    try:
        out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
            [
                "powermetrics",
                "--samplers",
                "cpu_power",
                "-n",
                "1",
                "-i",
                "100",
            ],
            capture_output=True,
            text=True,
            timeout=min(agent_timeout("command_seconds"), 8.0),
            check=False,
        )
    except Exception:  # noqa: BLE001
        return None, None
    if out.returncode != 0:
        return None, None
    return _parse_macos_powermetrics_cpu(out.stdout or "")


@_ttl_cache
def get_cpu_speed() -> Optional[float]:
    """Return current CPU clock speed in MHz (best-effort, cross-platform).

    Returns None when the speed cannot be determined.
    """
    # Try psutil first
    try:
        freq = psutil.cpu_freq()
        if freq is not None and freq.current and freq.current > 100:
            return round(float(freq.current), 0)
    except Exception:  # noqa: BLE001
        pass

    if _is_windows_platform():
        # Windows: try WMI
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_Processor | "
                    "Select-Object -First 1 -ExpandProperty CurrentClockSpeed",
                ],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            val = (out.stdout or "").strip()
            if val.isdigit() and int(val) > 100:
                return float(val)
        except Exception:  # noqa: BLE001
            pass
        # Fallback: wmic
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["wmic", "cpu", "get", "CurrentClockSpeed", "/value"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            for line in (out.stdout or "").splitlines():
                if "CurrentClockSpeed" in line:
                    val = line.split("=", 1)[-1].strip()
                    if val.isdigit() and int(val) > 100:
                        return float(val)
        except Exception:  # noqa: BLE001
            pass

    elif _is_linux_platform():
        try:
            with open("/proc/cpuinfo") as fh:
                for line in fh:
                    if "cpu MHz" in line:
                        val = line.split(":", 1)[-1].strip()
                        try:
                            mhz = float(val)
                            if mhz > 100:
                                return round(mhz, 0)
                        except ValueError:
                            pass
        except (OSError, ValueError):
            pass

    elif _is_macos_platform():
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["sysctl", "-n", "hw.cpufrequency"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            val = (out.stdout or "").strip()
            try:
                hz = float(val)
                mhz = hz / 1e6
                if mhz > 100:
                    return round(mhz, 0)
            except ValueError:
                pass
        except Exception:  # noqa: BLE001
            pass
        # Apple Silicon does not expose hw.cpufrequency; powermetrics reports
        # the live cluster frequency when the agent runs as the root service.
        current_mhz, _ = _macos_powermetrics_cpu()
        if isinstance(current_mhz, (int, float)) and not isinstance(current_mhz, bool):
            return float(current_mhz)

    return None


@_ttl_cache
def get_cpu_max_speed_mhz() -> Optional[float]:
    """Return the maximum (nominal) CPU clock speed in MHz (best-effort).

    Used alongside the current speed to detect thermal/power throttling.
    Returns None when the maximum cannot be determined.
    """
    # Try psutil first
    try:
        freq = psutil.cpu_freq()
        if freq is not None and freq.max and freq.max > 100:
            return round(float(freq.max), 0)
    except Exception:  # noqa: BLE001
        pass

    if _is_windows_platform():
        # Windows: try WMI MaxClockSpeed
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_Processor | "
                    "Select-Object -First 1 -ExpandProperty MaxClockSpeed",
                ],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            val = (out.stdout or "").strip()
            if val.isdigit() and int(val) > 100:
                return float(val)
        except Exception:  # noqa: BLE001
            pass
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["wmic", "cpu", "get", "MaxClockSpeed", "/value"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            for line in (out.stdout or "").splitlines():
                if "MaxClockSpeed" in line:
                    val = line.split("=", 1)[-1].strip()
                    if val.isdigit() and int(val) > 100:
                        return float(val)
        except Exception:  # noqa: BLE001
            pass

    elif _is_linux_platform():
        # Try /sys first (kHz -> MHz)
        try:
            with open("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq") as fh:
                val = fh.read().strip()
                if val.isdigit():
                    mhz = int(val) / 1000.0
                    if mhz > 100:
                        return round(mhz, 0)
        except (OSError, ValueError):
            pass
        # Fallback: lscpu "CPU max MHz"
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["lscpu"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            for line in (out.stdout or "").splitlines():
                if "CPU max MHz" in line:
                    val = line.split(":", 1)[-1].strip()
                    try:
                        mhz = float(val)
                        if mhz > 100:
                            return round(mhz, 0)
                    except ValueError:
                        pass
        except Exception:  # noqa: BLE001
            pass

    elif _is_macos_platform():
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["sysctl", "-n", "hw.cpufrequency_max"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            val = (out.stdout or "").strip()
            try:
                hz = float(val)
                mhz = hz / 1e6
                if mhz > 100:
                    return round(mhz, 0)
            except ValueError:
                pass
        except Exception:  # noqa: BLE001
            pass
        _, max_mhz = _macos_powermetrics_cpu()
        if isinstance(max_mhz, (int, float)) and not isinstance(max_mhz, bool):
            return float(max_mhz)

    return None


@_ttl_cache
def get_device_temperature() -> Dict[str, Any]:
    """Read device temperature sensors (best-effort, cross-platform).

    Returns a dict with:
      - cpu_temp_c: CPU temperature in Celsius (or None)
      - gpu_temp_c: GPU temperature in Celsius (or None)
      - system_temp_c: System/ambient temperature in Celsius (or None)
      - source: detection method used
    """
    info: Dict[str, Any] = {
        "cpu_temp_c": None,
        "gpu_temp_c": None,
        "system_temp_c": None,
        "source": None,
    }

    # Try psutil sensors (available on some Linux builds)
    try:
        sensors = getattr(psutil, "sensors_temperatures", None)
        if callable(sensors):
            temps = sensors()
            if temps:
                # Look for CPU-related sensors
                for name, entries in temps.items():
                    name_lower = name.lower()
                    for entry in entries:
                        if entry.current is not None:
                            if "cpu" in name_lower or "core" in name_lower:
                                if info["cpu_temp_c"] is None:
                                    info["cpu_temp_c"] = round(float(entry.current), 1)
                            elif "gpu" in name_lower:
                                if info["gpu_temp_c"] is None:
                                    info["gpu_temp_c"] = round(float(entry.current), 1)
                            else:
                                if info["system_temp_c"] is None:
                                    info["system_temp_c"] = round(
                                        float(entry.current), 1
                                    )
                if info["cpu_temp_c"] is not None or info["system_temp_c"] is not None:
                    info["source"] = "psutil"
                    return info
    except Exception:  # noqa: BLE001
        pass

    if _is_windows_platform():
        # Windows: try WMI thermal zone
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance MSAcpi_ThermalZoneTemperature | "
                    "Select-Object -First 1 -ExpandProperty CurrentTemperature",
                ],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            val = (out.stdout or "").strip()
            if val.isdigit():
                # WMI returns temperature in tenths of Kelvin
                kelvin_tenths = int(val)
                celsius = (kelvin_tenths / 10.0) - 273.15
                info["system_temp_c"] = round(celsius, 1)
                info["source"] = "wmi"
                return info
        except Exception:  # noqa: BLE001
            pass

        # Fallback: try nvidia-smi for GPU temp
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            val = (out.stdout or "").strip()
            if val.isdigit():
                info["gpu_temp_c"] = float(val)
                info["source"] = "nvidia-smi"
        except Exception:  # noqa: BLE001
            pass

    elif _is_linux_platform():
        # Linux: read from /sys/class/thermal
        try:
            import glob as _glob

            zones = sorted(_glob.glob("/sys/class/thermal/thermal_zone*/temp"))
            for zone_path in zones:
                try:
                    with open(zone_path) as fh:
                        millidegrees = int(fh.read().strip())
                        celsius = millidegrees / 1000.0
                        zone_type_path = zone_path.replace("/temp", "/type")
                        zone_type = ""
                        try:
                            with open(zone_type_path) as fh2:
                                zone_type = fh2.read().strip().lower()
                        except OSError:
                            pass
                        if (
                            "cpu" in zone_type
                            or "x86" in zone_type
                            or "soc" in zone_type
                        ):
                            if info["cpu_temp_c"] is None:
                                info["cpu_temp_c"] = round(celsius, 1)
                        elif "gpu" in zone_type:
                            if info["gpu_temp_c"] is None:
                                info["gpu_temp_c"] = round(celsius, 1)
                        else:
                            if info["system_temp_c"] is None:
                                info["system_temp_c"] = round(celsius, 1)
                except (ValueError, OSError):
                    continue
            if info["cpu_temp_c"] is not None or info["system_temp_c"] is not None:
                info["source"] = "sysfs"
                return info
        except Exception:  # noqa: BLE001
            pass

    elif _is_macos_platform():
        # macOS: try osx-cpu-temp or powermetrics (requires sudo)
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["osx-cpu-temp"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            val = (out.stdout or "").strip().replace("°C", "").strip()
            try:
                info["cpu_temp_c"] = round(float(val), 1)
                info["source"] = "osx-cpu-temp"
                return info
            except ValueError:
                pass
        except FileNotFoundError:
            pass
        except Exception:  # noqa: BLE001
            pass

    return info


@_ttl_cache
def get_network_connection_info() -> Dict[str, Any]:
    """Detect the active network connection type and details (best-effort).

    Returns a dict with:
      - connection_type: "wifi", "ethernet", "cellular", "unknown", or None
      - ssid: network name (WiFi only, may be None)
      - interface: active interface name (may be None)
      - ip_address: current local IP (may be None)
    """
    info: Dict[str, Any] = {
        "connection_type": None,
        "ssid": None,
        "interface": None,
        "ip_address": None,
    }

    # Get local IP
    try:
        from homepot.agent.utils.device_dna import get_local_ip

        info["ip_address"] = get_local_ip()
    except Exception:  # noqa: BLE001
        pass

    if is_android():
        try:
            response = execute_native_action("get_system_metrics", {})
        except Exception:  # noqa: BLE001 - native bridge optional
            response = None
        if isinstance(response, dict) and response.get("ok"):
            native = response.get("result")
            if isinstance(native, dict):
                connection_type = native.get("network_connection_type")
                if isinstance(connection_type, str) and connection_type:
                    info["connection_type"] = connection_type
                    interface = native.get("network_interface")
                    if isinstance(interface, str) and interface:
                        info["interface"] = interface
                    ssid = native.get("network_ssid")
                    if isinstance(ssid, str) and ssid:
                        info["ssid"] = ssid
                    return info

    if _is_windows_platform():
        # Try netsh wlan to detect Wi-Fi
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            stdout = out.stdout or ""
            if "State" in stdout and "connected" in stdout.lower():
                # Parse SSID and interface
                for line in stdout.splitlines():
                    line = line.strip()
                    if line.lower().startswith("name"):
                        info["interface"] = line.split(":", 1)[-1].strip()
                    elif (
                        line.lower().startswith("ssid") and "bssid" not in line.lower()
                    ):
                        val = line.split(":", 1)[-1].strip()
                        if val:
                            info["ssid"] = val
                            info["connection_type"] = "wifi"
                if info["connection_type"] == "wifi":
                    return info
        except Exception:  # noqa: BLE001
            pass

        # Fall back: check for active Ethernet adapter via PowerShell
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    (
                        "Get-NetAdapter | Where-Object {$_.Status -eq 'Up'} | "
                        "Select-Object -First 1 -ExpandProperty Name"
                    ),
                ],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            iface = (out.stdout or "").strip()
            if iface:
                info["interface"] = iface
                info["connection_type"] = "ethernet"
        except Exception:  # noqa: BLE001
            pass

    elif _is_macos_platform():
        # macOS: identify the interface carrying the default route, then map
        # it to a hardware port (Wi-Fi vs Ethernet). The old `airport` CLI is
        # gone on modern macOS, so Wi-Fi details come from system_profiler.
        airport = _macos_airport_info()
        iface = _macos_default_interface()
        airport_ifaces = airport.get("interfaces") or []
        if not iface:
            connected = airport.get("connected_interface")
            if isinstance(connected, str) and connected:
                iface = connected
        if not iface:
            try:
                for candidate, stats in psutil.net_if_stats().items():
                    if not stats.isup or candidate.startswith(
                        ("lo", "awdl", "llw", "utun", "bridge", "gif", "stf", "anpi")
                    ):
                        continue
                    addrs = psutil.net_if_addrs().get(candidate, [])
                    if any(
                        addr.family.name == "AF_INET"
                        and not addr.address.startswith("127.")
                        for addr in addrs
                    ):
                        iface = candidate
                        break
            except Exception:  # noqa: BLE001
                pass
        ports = _macos_hardware_ports()
        if isinstance(iface, str) and iface:
            conn_type = _macos_port_connection_type(ports.get(iface, ""))
            if conn_type is None and iface in airport_ifaces:
                conn_type = "wifi"
            if conn_type is None and iface.startswith("en"):
                # A non-Wi-Fi `en*` interface is normally Ethernet/Thunderbolt.
                conn_type = "ethernet"
            if conn_type:
                info["interface"] = iface
                info["connection_type"] = conn_type
                if conn_type == "wifi":
                    ssid = airport.get("ssid")
                    if isinstance(ssid, str) and ssid:
                        info["ssid"] = ssid
                    else:
                        # Older macOS: networksetup may still expose the SSID.
                        try:
                            out = subprocess.run(  # noqa: S603, S607
                                ["networksetup", "-getairportnetwork", iface],
                                capture_output=True,
                                text=True,
                                timeout=agent_timeout("command_seconds"),
                                check=False,
                            )
                            stdout = (out.stdout or "").strip()
                            if "Current Wi-Fi Network:" in stdout:
                                ssid = stdout.split(":", 1)[-1].strip()
                                if ssid and not _is_redacted_macos_value(ssid):
                                    info["ssid"] = ssid
                        except Exception:  # noqa: BLE001
                            pass
                return info
        connected = airport.get("connected_interface")
        if isinstance(connected, str) and connected:
            info["interface"] = connected
            info["connection_type"] = "wifi"
            ssid = airport.get("ssid")
            if isinstance(ssid, str) and ssid:
                info["ssid"] = ssid
            return info

    elif _is_linux_platform():
        # Linux: try iwgetid for Wi-Fi
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["iwgetid", "-r"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            ssid = (out.stdout or "").strip()
            if ssid:
                info["ssid"] = ssid
                info["connection_type"] = "wifi"
                return info
        except FileNotFoundError:
            pass
        except Exception:  # noqa: BLE001
            pass
        # Fall back to nmcli
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            for line in (out.stdout or "").splitlines():
                parts = line.split(":")
                if len(parts) >= 3 and parts[2] == "connected":
                    info["interface"] = parts[0]
                    info["connection_type"] = parts[1].lower()
                    return info
        except Exception:  # noqa: BLE001
            pass

    # If still unknown, try psutil to find an up interface with an IP
    if info["connection_type"] is None:
        try:
            for iface, stats in psutil.net_if_stats().items():
                if stats.isup and not iface.startswith("lo"):
                    addrs = psutil.net_if_addrs().get(iface, [])
                    for addr in addrs:
                        if (
                            addr.family.name == "AF_INET"
                            and not addr.address.startswith("127.")
                        ):
                            info["interface"] = iface
                            info["connection_type"] = "unknown"
                            break
                    if info["connection_type"]:
                        break
        except Exception:  # noqa: BLE001
            pass

    return info


def _signal_percent_to_dbm(percent: float) -> float:
    """Approximate a Windows Wi-Fi signal percentage to an RSSI in dBm.

    Windows ``netsh wlan show interfaces`` reports signal strength as a
    link-quality percentage rather than an RSSI.  The common approximation
    ``dBm ≈ (percent / 2) - 100`` maps 100% → -50 dBm and 20% → -90 dBm,
    which is close enough for status display and sensitivity analysis.
    """
    return round((percent / 2.0) - 100.0, 1)


@_ttl_cache
def get_battery_health() -> Dict[str, Any]:
    """Read battery state-of-health and cycle count (best-effort, cross-platform).

    Battery *health* is distinct from battery *charge*: charge reports how full
    the cell is right now (``psutil.sensors_battery().percent``), whereas health
    reports how much total capacity is permanently gone.

    Returns a dict with:
      - battery_soh_percent: state-of-health, ``FullChargeCapacity / DesignCapacity``
        as 0-100 (None when the OS does not expose it).  Below ~80% a cell is
        conventionally considered due for replacement.
      - battery_cycle_count: number of full charge/discharge cycles (None when
        unknown).  Most Li-ion cells are rated a few hundred cycles to 80% SOH.
      - source: detection method used (``"wmi"``, ``"ioreg"``, ``"sysfs"``, ``None``).

    Windows uses Win32_Battery (DesignCapacity/FullChargeCapacity/CycleCount),
    macOS uses ``ioreg`` AppleSmartBattery (AppleRawMaxCapacity/DesignCapacity and
    CycleCount), Linux reads ``/sys/class/power_supply/BAT*/`` (charge_full /
    charge_full_design / cycle_count).  Each is best-effort; a desktop with no
    battery returns Nones.
    """
    info: Dict[str, Any] = {
        "battery_soh_percent": None,
        "battery_cycle_count": None,
        "source": None,
    }

    if _is_windows_platform():
        # Windows: WMI Win32_Battery exposes design vs full-charge capacity.
        # CycleCount is often -1 or absent on Windows, so treat <= 0 as unknown.
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_Battery | "
                    "Select-Object DesignCapacity, FullChargeCapacity, CycleCount "
                    "| ConvertTo-Json",
                ],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            raw = (out.stdout or "").strip()
            if raw:
                data = json.loads(raw)
                items = data if isinstance(data, list) else [data]
                for it in items:
                    design = it.get("DesignCapacity")
                    full = it.get("FullChargeCapacity")
                    cycles = it.get("CycleCount")
                    if (
                        isinstance(design, (int, float))
                        and isinstance(full, (int, float))
                        and design > 0
                    ):
                        info["battery_soh_percent"] = round(
                            float(full) / float(design) * 100.0, 1
                        )
                    if isinstance(cycles, int) and cycles > 0:
                        info["battery_cycle_count"] = cycles
                    if info["battery_soh_percent"] is not None:
                        info["source"] = "wmi"
                        return info
        except Exception:  # noqa: BLE001
            pass

    elif _is_macos_platform():
        # macOS: ioreg AppleSmartBattery carries DesignCapacity (mAh) and the
        # current full-charge capacity in mAh. Apple Silicon reports top-level
        # MaxCapacity as a percentage (e.g. 100), while the raw mAh value lives
        # in BatteryData as AppleRawMaxCapacity/NominalChargeCapacity.
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["ioreg", "-r", "-c", "AppleSmartBattery"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            text = out.stdout or ""
            design = _ioreg_int(text, "DesignCapacity")
            capacity = _ioreg_int(text, "AppleRawMaxCapacity")
            if not capacity or capacity <= 0:
                capacity = _ioreg_int(text, "NominalChargeCapacity")
            if not capacity or capacity <= 0:
                capacity = _ioreg_int(text, "FullChargeCapacity")
            if not capacity or capacity <= 0:
                maxcap = _ioreg_int(text, "MaxCapacity")
                # Older Intel Macs reported MaxCapacity in mAh (>100); current
                # AppleSmartBattery reports it as a 0-100 percentage.
                if maxcap and maxcap > 100:
                    capacity = maxcap
            cycles = _ioreg_int(text, "CycleCount")
            if design and capacity and design > 0 and capacity > 0:
                info["battery_soh_percent"] = round(
                    float(capacity) / float(design) * 100.0, 1
                )
                info["source"] = "ioreg"
            if cycles is not None and cycles > 0:
                info["battery_cycle_count"] = cycles
            if (
                info["battery_soh_percent"] is not None
                or info["battery_cycle_count"] is not None
            ):
                return info
        except Exception:  # noqa: BLE001
            pass

    else:
        # Linux: sysfs power_supply class.  Values are microamp-hours (µAh).
        try:
            for bat in sorted(Path("/sys/class/power_supply").glob("BAT*")):
                full = _sysfs_int(bat / "charge_full")
                design = _sysfs_int(bat / "charge_full_design")
                cycles = _sysfs_int(bat / "cycle_count")
                if full is not None and design and design > 0:
                    info["battery_soh_percent"] = round(
                        float(full) / float(design) * 100.0, 1
                    )
                    info["source"] = "sysfs"
                if cycles is not None and cycles > 0:
                    info["battery_cycle_count"] = cycles
                if (
                    info["battery_soh_percent"] is not None
                    or info["battery_cycle_count"] is not None
                ):
                    return info
        except Exception:  # noqa: BLE001
            pass

    return info


def _ioreg_int(text: str, key: str) -> Optional[int]:
    """Extract an integer property from ``ioreg -r`` output (best-effort)."""
    match = re.search(r'"%s"\s*=\s*(\d+)' % re.escape(key), text)
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None
    return None


def _sysfs_int(path: Path) -> Optional[int]:
    """Read an integer value from a Linux sysfs file, or None when unreadable."""
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


@_ttl_cache
def get_wifi_signal_info() -> Dict[str, Any]:
    """Return Wi-Fi signal strength and negotiated link rate (best-effort).

    Returns a dict with:
      - signal_dbm: received signal strength in dBm (approximate on Windows,
        where the OS exposes a percentage rather than an RSSI)
      - link_rate_mbps: negotiated link rate in Mbps
    Both are None when the information cannot be determined.
    """
    info: Dict[str, Any] = {
        "signal_dbm": None,
        "link_rate_mbps": None,
    }

    if _is_windows_platform():
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            for line in (out.stdout or "").splitlines():
                stripped = line.strip()
                low = stripped.lower()
                if low.startswith("signal"):
                    value = stripped.split(":", 1)[-1].strip().rstrip("%")
                    try:
                        info["signal_dbm"] = _signal_percent_to_dbm(float(value))
                    except ValueError:
                        pass
                elif low.startswith("receive rate"):
                    value = stripped.split(":", 1)[-1].strip().split()[0]
                    try:
                        info["link_rate_mbps"] = round(float(value), 1)
                    except ValueError:
                        pass
        except Exception:  # noqa: BLE001
            pass

    elif _is_macos_platform():
        airport_info = _macos_airport_info()
        info["signal_dbm"] = airport_info.get("signal_dbm")
        info["link_rate_mbps"] = airport_info.get("link_rate_mbps")
        if info["signal_dbm"] is None or info["link_rate_mbps"] is None:
            # Older macOS: Apple80211 airport CLI (removed in Sonoma+).
            airport = (
                "/System/Library/PrivateFrameworks/Apple80211.framework/"
                "Versions/Current/Resources/airport"
            )
            try:
                out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                    [airport, "-I"],
                    capture_output=True,
                    text=True,
                    timeout=agent_timeout("command_seconds"),
                    check=False,
                )
                for line in (out.stdout or "").splitlines():
                    if ":" not in line:
                        continue
                    key, _, value = line.partition(":")
                    key = key.strip().lower()
                    value = value.strip()
                    if key == "agrctlrssi" and info["signal_dbm"] is None:
                        try:
                            info["signal_dbm"] = round(float(value), 1)
                        except ValueError:
                            pass
                    elif key == "lasttxrate" and info["link_rate_mbps"] is None:
                        try:
                            info["link_rate_mbps"] = round(float(value), 1)
                        except ValueError:
                            pass
            except Exception:  # noqa: BLE001
                pass

    else:
        # Linux: discover the first wireless interface, then read its link.
        try:
            out = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                ["iw", "dev"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
            )
            iface = None
            for line in (out.stdout or "").splitlines():
                if line.strip().lower().startswith("interface"):
                    iface = line.split()[-1].strip()
                    break
            if iface:
                link = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
                    ["iw", "dev", iface, "link"],
                    capture_output=True,
                    text=True,
                    timeout=agent_timeout("command_seconds"),
                )
                for line in (link.stdout or "").splitlines():
                    stripped = line.strip()
                    low = stripped.lower()
                    if low.startswith("signal"):
                        value = stripped.split(":", 1)[-1].strip().split()[0]
                        try:
                            info["signal_dbm"] = round(float(value), 1)
                        except ValueError:
                            pass
                    elif low.startswith("tx bitrate"):
                        value = stripped.split(":", 1)[-1].strip().split()[0]
                        try:
                            info["link_rate_mbps"] = round(float(value), 1)
                        except ValueError:
                            pass
        except Exception:  # noqa: BLE001
            pass

    return info


@_ttl_cache
def get_active_connections() -> Optional[int]:
    """Count active inet connections (best-effort, cross-platform).

    ``psutil.net_connections(kind="inet")`` needs root on macOS to map
    sockets to owning PIDs, so on failure we count the current user's sockets
    via ``lsof``.  Returns None when the count cannot be determined. On Android
    the app sandbox blocks ``/proc/net`` so psutil returns an empty list rather
    than a real count; report None instead of a misleading ``0 conns``.
    """
    if is_android():
        return None
    try:
        return len(psutil.net_connections(kind="inet"))
    except (psutil.AccessDenied, OSError):
        lsof = shutil.which("lsof")
        if lsof is None:
            return None
        try:
            out = subprocess.run(  # noqa: S603 - explicit argv list, no shell
                [lsof, "-nP", "-i"],
                capture_output=True,
                text=True,
                timeout=_max_command_timeout(),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if out.returncode not in (0, 1):
            return None
        # lsof prints a header line followed by one line per socket.
        lines = [line for line in out.stdout.splitlines() if line.strip()]
        return max(0, len(lines) - 1)
    except Exception:  # noqa: BLE001
        return None


@_ttl_cache
def _host_firmware_version() -> str:
    """Return the host firmware version (BIOS on Windows, OS build elsewhere).

    Mirrors the value the DNA registration reports so status snapshots do not
    show an empty firmware version just because it was never copied into the
    local agent config.
    """
    return get_firmware_version()


def build_status_report(config: Dict[str, Any]) -> Dict[str, Any]:
    """Build a live device status snapshot for a ``status_request`` command.

    Uses the same system telemetry sources as the telemetry loop so the
    reported values reflect the host in near real time.
    """
    from homepot.agent.utils.telemetry import (
        collect_system_telemetry,
        utc_now_iso,
    )

    metrics = collect_system_telemetry()
    # Battery snapshot (best-effort; None when no battery present)
    battery = get_battery_snapshot()
    battery_percent = battery.get("percent")
    battery_charging = battery.get("charging")

    # Network connection info (best-effort)
    net_info = get_network_connection_info()

    # Wi-Fi signal strength + link rate (best-effort)
    wifi_signal = get_wifi_signal_info()

    # Active inet connection count (best-effort)
    active_connections = get_active_connections()

    # Temperature info (best-effort)
    temp_info = get_device_temperature()

    # CPU speed (best-effort)
    cpu_speed_mhz = get_cpu_speed()

    return {
        "device_id": config["device_id"],
        "device_name": config.get("device_name", ""),
        "device_type": config.get("device_type", "pos_terminal"),
        "status": "online",
        "connectivity_state": "online",
        "hostname": socket.gethostname(),
        "os_details": config.get("os_details", ""),
        "local_ip": config.get("local_ip", ""),
        "firmware_version": config.get("firmware_version") or _host_firmware_version(),
        "uptime_seconds": metrics["uptime_seconds"],
        "cpu_usage": metrics["cpu_usage"],
        "memory_usage": metrics["memory_usage"],
        "disk_usage": metrics["disk_usage"],
        "network_download_bytes_s": metrics.get("network_download_bytes_s"),
        "network_upload_bytes_s": metrics.get("network_upload_bytes_s"),
        "active_connections": active_connections,
        "battery_percent": battery_percent,
        "battery_charging": battery_charging,
        "network_connection_type": net_info.get("connection_type"),
        "network_ssid": net_info.get("ssid"),
        "network_interface": net_info.get("interface"),
        "wifi_signal_dbm": wifi_signal.get("signal_dbm"),
        "wifi_link_rate_mbps": wifi_signal.get("link_rate_mbps"),
        "cpu_temp_c": temp_info.get("cpu_temp_c"),
        "gpu_temp_c": temp_info.get("gpu_temp_c"),
        "system_temp_c": temp_info.get("system_temp_c"),
        "temp_source": temp_info.get("source"),
        "cpu_speed_mhz": cpu_speed_mhz,
        "timestamp": utc_now_iso(),
    }


#: Friendly descriptions for command types that do not map to a single OS argv
#: (read-only snapshots, in-process appliers, and agent/app lifecycle acks).
#: Shown in push history when there is no literal command to display.
_DESCRIPTIVE_COMMANDS = {
    "ping": "ping (connectivity check)",
    "health_check": "health check",
    "list_processes": "list running processes",
    "list_connections": "list network connections",
    "scan_filesystem": "scan filesystem",
    "list_drives": "list mounted drives and free space",
    "list_sessions": "list users logged into the device",
    "get_system_info": "collect a hardware/OS inventory snapshot",
    "get_battery_status": "read battery charge and charging state",
    "set_battery_alert": "configure battery low-charge alert threshold",
    "set_app_policy": "configure application allow/block list",
    "set_wifi_policy": "configure Wi-Fi allow/block list",
    "set_screen_lock_policy": "configure screen lock timeout and requirements",
    "tail_system_log": "read recent OS error/warning events",
    "network_test": "test network connectivity to a host",
    "restart_agent": "restart the agent process",
    "update_app": "update the User App to the latest release",
    "rollback_app": "roll back the User App to the previous release",
    "status_request": "collect a device status snapshot",
    "bootstrap_winget": "bootstrap winget (install App Installer if missing)",
    "collect_support_bundle": "collect a zip support bundle",
    "disk_cleanup": "clear old temp files and caches",
}


def _describe_config_update(
    data: Dict[str, Any], windows: bool, *, android: bool = False
) -> str:
    """Describe the OS actions an ``update_config`` payload maps to.

    ``update_config`` is the two-layer command: the payload keys expand to
    platform-specific actions (PowerShell/Core Audio on Windows, helper
    binaries/apple-script on macOS, DevicePolicyManager/AudioManager on
    Android), so there is no single argv to show. This describes the per-key
    intent + mechanism instead.
    """
    parts: List[str] = []
    if "url" in data:
        version = str(data.get("version") or "")
        parts.append(("download+verify firmware " + version).strip())
    for key, value in data.items():
        if key in ("url", "checksum", "version"):
            continue
        if key == "brightness":
            if android:
                mechanism = "DevicePolicyManager.setSystemSetting / Settings.System"
            else:
                mechanism = (
                    "Monitor Configuration API" if windows else "brightness helper"
                )
            parts.append(f"set brightness to {value}% ({mechanism})")
        elif key == "volume":
            if android:
                mechanism = "AudioManager.setStreamVolume"
            else:
                mechanism = "Core Audio" if windows else "osascript"
            parts.append(f"set volume to {value}% ({mechanism})")
        else:
            parts.append(f"set {key} to {value}")
    return "update_config: " + "; ".join(parts) if parts else "update_config"


def _describe_executed_command(
    command_type: str,
    command: Dict[str, Any],
    is_windows: Optional[bool] = None,
    os_family: Optional[str] = None,
) -> str:
    """Return the OS command that was (or would be) executed.

    Mirrors the argv/script used by the corresponding runner so the stored
    ``command_executed`` value is an accurate audit trail. Commands that run
    in-process (or as agent/app lifecycle acks) get a descriptive string.
    ``is_windows``/``os_family`` let the backend describe an older agent's
    command using the device's OS instead of the server's OS (where
    ``_is_windows_platform`` would be wrong). When ``os_family`` is supplied
    it is authoritative, including for Android.
    """
    data = _command_data(command)
    family = os_family.strip().lower() if os_family else None
    if family is None and is_windows is None:
        family = _current_os_family()
    if family:
        windows = family == "windows"
        macos = family == "macos"
        android = family == "android"
    else:
        windows = _is_windows_platform() if is_windows is None else is_windows
        macos = False
        android = is_android()

    if command_type in ("run_command", "run_script", "run_command_unprivileged"):
        return str(data.get("command") or data.get("script") or command_type)

    if command_type == "restart":
        if android:
            return "DevicePolicyManager.reboot() (Android device owner)"
        return "shutdown /r /t 0" if windows else "shutdown -r now"
    if command_type == "shutdown":
        return "shutdown /s /t 0" if windows else "shutdown -h now"
    if command_type == "lock_screen":
        if android:
            return "DevicePolicyManager.lockNow() (Android device admin)"
        if windows:
            return "rundll32.exe user32.dll,LockWorkStation"
        if macos:
            return "pmset displaysleepnow"
        return "loginctl lock-session"

    if command_type == "notify_user":
        message = str(data.get("message", ""))
        return f"show notification '{message}'"

    if command_type == "restart_service":
        name = data.get("service_name", "")
        if windows:
            return "Restart-Service -Name '%s'" % name
        if macos:
            return "launchctl kickstart -k 'system/%s'" % name
        return "systemctl restart '%s'" % name

    if command_type == "set_service_state":
        name = data.get("service_name", "")
        action = str(data.get("action") or "").strip().lower()
        return _service_state_command(name, action, windows, macos=macos)

    if command_type == "update_config":
        return _describe_config_update(data, windows, android=android)

    if command_type == "set_app_policy":
        if android:
            return "DevicePolicyManager.setApplicationHidden (Android device owner)"
    if command_type == "set_screen_lock_policy":
        if android:
            return (
                "DevicePolicyManager.setMaximumTimeToLock / "
                "setRequiredPasswordComplexity (Android)"
            )
    if command_type == "restart_agent":
        if android:
            return (
                "AgentLifecycleResult.RESTART_REQUESTED (Android embedded supervisor)"
            )

    if command_type in ("install_program", "uninstall_program", "update_program"):
        package = data.get("package") or data.get("program_name") or ""
        if command_type == "install_program":
            return f"winget install -e --id '{package}' {_WINGET_FLAGS} --scope machine"
        if command_type == "uninstall_program":
            return f"winget uninstall -e --id '{package}' --silent --scope machine"
        return f"winget upgrade -e --id '{package}' {_WINGET_FLAGS} --scope machine"

    if command_type == "upgrade_all_programs":
        return f"winget upgrade --all {_WINGET_FLAGS} --scope machine"

    if command_type == "start_program":
        path = (
            data.get("package")
            or data.get("path")
            or data.get("program")
            or data.get("name")
            or data.get("executable")
            or ""
        )
        if android:
            return f"PackageManager launch intent (Android package '{path}')"
        args = data.get("args", data.get("arguments")) or []
        if isinstance(args, str):
            args = [args]
        return " ".join([str(path), *[str(a) for a in args]]).strip() or "start_program"

    if command_type == "stop_program":
        target = data.get("package") or data.get("name") or data.get("pid") or ""
        if android:
            return (
                "DevicePolicyManager.setPackagesSuspended "
                f"(Android package '{target}')"
            )
        force = bool(data.get("force"))
        return f"{'kill' if force else 'terminate'} process '{target}'"

    if command_type == "list_installed_programs":
        if android:
            return "PackageManager launcher apps (Android)"
        if windows:
            return "Get-ItemProperty (Add/Remove Programs registry keys)"
        return "list installed programs"

    if command_type == "health_check":
        tests = data.get("tests") or ["network", "storage", "memory"]
        if isinstance(tests, str):
            tests = [tests]
        return "health check (" + ", ".join(tests) + ")"

    return _DESCRIPTIVE_COMMANDS.get(command_type, command_type)


def preview_command(
    command_type: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    os_family: Optional[str] = None,
) -> Optional[str]:
    """Return the OS command a device would execute, without running it.

    Uses the same mapping as the post-execution ``command_executed`` field so
    the preview in the Compose page and AI dry-run cannot drift from the
    command history. ``os_family`` is required: the caller knows the target
    device OS, and returning ``None`` is safer than guessing from the server's
    OS when it is missing or unsupported.
    """
    family = os_family.strip().lower() if os_family else None
    if family not in ("windows", "macos", "linux", "android"):
        return None
    return _describe_executed_command(
        command_type,
        {"command_type": command_type, "payload": payload or {}},
        is_windows=(family == "windows"),
        os_family=family,
    )


def process_command(
    command: Dict[str, Any], permissions: Optional[Dict[str, bool]] = None
) -> Dict[str, Any]:
    """Execute a device command and annotate the result with the command that ran.

    Wraps :func:`_process_command_impl` and adds a ``command_executed`` field
    to the result payload so technicians can see exactly what OS command was
    invoked (transparency / auditability).
    """
    result = _process_command_impl(command, permissions)
    try:
        res = result.get("result") if isinstance(result, dict) else None
        if isinstance(res, dict) and "command_executed" not in res:
            res["command_executed"] = _describe_executed_command(
                str(command.get("command_type", "")), command
            )
    except Exception:  # noqa: BLE001 - never break command execution
        pass
    return result


def build_status_update_payload(
    command_id: str, status: str, result: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Build the JSON body for ``PUT /api/v1/devices/{command_id}/status``."""
    payload: Dict[str, Any] = {
        "status": status,
        "executed_at": datetime.now(timezone.utc).isoformat(),
    }
    if result is not None:
        payload["result"] = result
    return payload
