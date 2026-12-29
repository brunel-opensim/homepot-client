"""Real device agent runtime for registration, heartbeat, telemetry, and IPC."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import platform
import secrets

try:
    import psutil
except ImportError:
    psutil = None  # type: ignore[assignment]
import signal
import socket
import ssl
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, cast

import httpx

from homepot.agent.android_bridge import (
    EVENT_LIFECYCLE_CHANGED,
    EVENT_RUNTIME_ALIVE,
    EVENT_STATUS_CHANGED,
    EVENT_TOKEN_REFRESH_NEEDED,
    AgentLifecycleResult,
    emit_agent_event,
    get_android_config,
    get_android_config_path,
    get_android_files_dir,
    get_android_push_token,
    get_android_release,
    register_push_token_listener,
    unregister_push_token_listener,
)
from homepot.agent.credential_storage import (
    CredentialStorage,
    create_credential_storage,
)
from homepot.agent.utils.alerts import AlertEvaluator
from homepot.agent.utils.command_journal import CommandJournal
from homepot.agent.utils.command_poller import (
    RESTART_AGENT_EXIT_CODE,
    UNPAIRED_EXIT_CODE,
    UNPAIRED_MARKER,
    _emit_app_action_request,
    build_status_report,
    build_status_update_payload,
    fetch_device_permissions,
    get_active_connections,
    get_battery_health,
    get_battery_snapshot,
    get_cpu_max_speed_mhz,
    get_cpu_speed,
    get_device_temperature,
    get_wifi_signal_info,
    parse_pending_commands,
    process_command,
    should_route_command_to_ipc,
)
from homepot.agent.utils.device_dna import get_local_ip, get_mac_address, get_wan_ip
from homepot.agent.utils.errors import (
    DeviceRemovedError,
    DeviceSuspendedError,
    PermanentDeliveryError,
    classify_status,
)
from homepot.agent.utils.heartbeat import build_heartbeat_payload, utc_now_iso
from homepot.agent.utils.host_info import get_firmware_version
from homepot.agent.utils.hostname_encoding import idna_encode_url
from homepot.agent.utils.http_client import ResettableAsyncClient
from homepot.agent.utils.log_setup import (
    configure_agent_logging,
    logging_config_from_config,
)
from homepot.agent.utils.os_identity import (
    detect_os_details,
    ensure_android_os_details,
    is_android,
    looks_like_android,
)
from homepot.agent.utils.proxy_settings import build_httpx_proxy_kwargs
from homepot.agent.utils.push_listener import create_push_listener, request_push_wake
from homepot.agent.utils.real_device_discovery import get_connected_peripherals
from homepot.agent.utils.retry_queue import RetryQueue
from homepot.agent.utils.security_checks import collect_security_posture
from homepot.agent.utils.submission_log import SubmissionLog
from homepot.agent.utils.telemetry import (
    build_telemetry_payload,
    collect_pos_signals,
    measure_network_latency_ms,
)
from homepot.agent.utils.timeouts import agent_timeout, configure_timeouts

logger = logging.getLogger(__name__)

# Local IPC needs FastAPI/uvicorn/pydantic on desktop; Android embeds only the
# runtime kernel and skips the loopback server entirely.
_LOCAL_IPC_AVAILABLE = False
if not is_android():
    try:
        from uvicorn import Config, Server

        from homepot.agent.utils.local_ipc import (
            LocalAgentState,
            create_local_ipc_app,
            push_pending_command,
            update_local_agent_state,
        )

        _LOCAL_IPC_AVAILABLE = True
    except ImportError:
        logger.info("Local IPC dependencies unavailable; IPC server disabled")

# Track agent process start time for uptime reporting
_AGENT_START_TIME = time.monotonic()

# Track last successful activity per background task (for watchdog)
_TASK_LAST_ACTIVITY: Dict[str, float] = {}

# Security posture fields cached by ``security_loop`` and attached to the next
# telemetry payload. Missing values are treated as ``unknown`` by the server.
# Free-form shell command types that must revalidate the current Manage grant
# immediately before execution, rather than trusting a poll-cycle cache.
_SHELL_COMMAND_TYPES = frozenset(
    {"run_command", "run_script", "run_command_unprivileged"}
)

_SECURITY_METRIC_KEYS = (
    "av_status",
    "av_real_time_protection",
    "av_definitions_age_days",
    "active_threat_count",
    "firewall_status",
    "os_security_update_age_days",
    "agent_file_integrity_digest",
    "agent_file_integrity_scope",
    "agent_file_integrity_file_count",
    "disk_encryption_status",
    "secure_boot_status",
    "pending_reboot",
    "pending_update_count",
    "app_service_status",
    "app_service_name",
    "clock_skew_seconds",
    "wifi_band",
    "wifi_channel",
    "network_interface_errors",
    "packet_loss_percent",
    "network_quality_status",
    "smart_disk_status",
    "thermal_throttling",
)


def _apply_security_metrics(
    payload: Dict[str, Any], agent_state: Optional[Dict[str, Any]]
) -> None:
    """Attach the latest cached security posture to a telemetry payload.

    ``security_loop`` runs less often than telemetry, so each payload carries
    the most recent snapshot. ``None`` values are omitted; the server treats a
    missing field as ``unknown``.
    """
    if agent_state is None:
        return
    security = agent_state.get("security")
    if not isinstance(security, dict):
        return
    for key in _SECURITY_METRIC_KEYS:
        value = security.get(key)
        if value is not None:
            payload[key] = value


_AV_STATUS_LABELS = {
    "yes": "antivirus enabled",
    "no": "antivirus disabled",
    "none": "no antivirus",
    "unknown": "antivirus unknown",
}
_REAL_TIME_LABELS = {
    "yes": "real-time protection enabled",
    "no": "real-time protection disabled",
    "unknown": "real-time protection unknown",
}
_FIREWALL_LABELS = {
    "yes": "firewall enabled",
    "no": "firewall disabled",
    "unknown": "firewall unknown",
}

_ENCRYPTION_LABELS = {
    "yes": "disk encryption enabled",
    "no": "disk encryption disabled",
    "partial": "disk encryption partial",
    "unknown": "disk encryption unknown",
}
_SECURE_BOOT_LABELS = {
    "yes": "secure boot enabled",
    "no": "secure boot disabled",
    "unknown": "secure boot unknown",
}

_REBOOT_LABELS = {
    "yes": "reboot required",
    "no": "no reboot required",
    "unknown": "reboot status unknown",
}

_APP_SERVICE_LABELS = {
    "running": "service running",
    "stopped": "service stopped",
    "unknown": "service status unknown",
}

_NETWORK_QUALITY_LABELS = {
    "good": "network quality good",
    "fair": "network quality fair",
    "poor": "network quality poor",
    "unknown": "network quality unknown",
}

_SMART_DISK_LABELS = {
    "healthy": "disk health healthy",
    "warning": "disk health warning",
    "failing": "disk health failing",
    "unknown": "disk health unknown",
}
_THERMAL_LABELS = {
    "yes": "thermal throttling active",
    "no": "no thermal throttling",
    "unknown": "thermal throttling unknown",
}


def _format_security_status(security: Dict[str, Any]) -> str:
    """Build a one-line, human-readable summary of the cached posture."""
    av = str(security.get("av_status") or "unknown").lower()
    real_time = str(security.get("av_real_time_protection") or "unknown").lower()
    definitions = security.get("av_definitions_age_days")
    threats = security.get("active_threat_count")
    firewall = str(security.get("firewall_status") or "unknown").lower()
    encryption = str(security.get("disk_encryption_status") or "unknown").lower()
    secure_boot = str(security.get("secure_boot_status") or "unknown").lower()
    reboot = str(security.get("pending_reboot") or "unknown").lower()
    pending_updates = security.get("pending_update_count")
    app_service = str(security.get("app_service_status") or "unknown").lower()
    clock_skew = security.get("clock_skew_seconds")
    network_quality = str(security.get("network_quality_status") or "unknown").lower()
    smart_disk = str(security.get("smart_disk_status") or "unknown").lower()
    thermal = str(security.get("thermal_throttling") or "unknown").lower()

    av_label = _AV_STATUS_LABELS.get(av, f"antivirus {av}")
    real_time_label = _REAL_TIME_LABELS.get(
        real_time, f"real-time protection {real_time}"
    )
    firewall_label = _FIREWALL_LABELS.get(firewall, f"firewall {firewall}")
    encryption_label = _ENCRYPTION_LABELS.get(
        encryption, f"disk encryption {encryption}"
    )
    secure_boot_label = _SECURE_BOOT_LABELS.get(
        secure_boot, f"secure boot {secure_boot}"
    )
    reboot_label = _REBOOT_LABELS.get(reboot, f"reboot {reboot}")
    app_service_label = _APP_SERVICE_LABELS.get(app_service, f"service {app_service}")
    network_quality_label = _NETWORK_QUALITY_LABELS.get(
        network_quality, f"network quality {network_quality}"
    )
    smart_disk_label = _SMART_DISK_LABELS.get(smart_disk, f"disk health {smart_disk}")
    thermal_label = _THERMAL_LABELS.get(thermal, f"thermal throttling {thermal}")
    defs_text = f"{int(definitions)}d" if isinstance(definitions, int) else "unknown"
    threats_text = str(int(threats)) if isinstance(threats, int) else "unknown"
    message = (
        f"Security check: {av_label} | {real_time_label}"
        f" | definitions {defs_text} | threats {threats_text}"
        f" | {firewall_label}"
    )
    message += f" | {encryption_label}"
    message += f" | {secure_boot_label}"
    message += f" | {reboot_label}"
    if isinstance(pending_updates, int):
        message += f" | pending updates {pending_updates}"
    message += f" | {app_service_label}"
    if isinstance(clock_skew, int) and not isinstance(clock_skew, bool):
        message += f" | clock skew {clock_skew}s"
    message += f" | {network_quality_label}"
    message += f" | {smart_disk_label}"
    message += f" | {thermal_label}"
    updates = security.get("os_security_update_age_days")
    if isinstance(updates, int):
        message += f" | updates {updates}d"
    integrity = security.get("agent_file_integrity")
    if isinstance(integrity, str):
        message += f" | integrity {integrity}"
    else:
        # The server derives match/mismatch from this digest against its
        # per-device baseline; the agent can only show that the check ran.
        digest = security.get("agent_file_integrity_digest")
        if isinstance(digest, str) and digest:
            scope = security.get("agent_file_integrity_scope") or "unknown"
            message += f" | integrity {scope} {digest[:8]}"
    return message


def _security_status_level(security: Dict[str, Any]) -> str:
    """Return ``warning`` when the cached posture has a definite problem."""
    if security.get("av_status") in {"no", "none"}:
        return "warning"
    if security.get("av_real_time_protection") == "no":
        return "warning"
    if security.get("firewall_status") == "no":
        return "warning"
    if security.get("disk_encryption_status") in {"no", "partial"}:
        return "warning"
    if security.get("secure_boot_status") == "no":
        return "warning"
    if security.get("pending_reboot") == "yes":
        return "warning"
    if security.get("app_service_status") == "stopped":
        return "warning"
    skew = security.get("clock_skew_seconds")
    if isinstance(skew, int) and not isinstance(skew, bool) and abs(skew) > 300:
        return "warning"
    if security.get("network_quality_status") == "poor":
        return "warning"
    if security.get("smart_disk_status") in {"warning", "failing"}:
        return "warning"
    if security.get("thermal_throttling") == "yes":
        return "warning"
    threats = security.get("active_threat_count")
    if isinstance(threats, int) and threats > 0:
        return "warning"
    return "info"


# Set when the device has been unpaired (credentials revoked / 403) so the
# graceful shutdown ends with UNPAIRED_EXIT_CODE (the Electron supervisor
# stops the agent without counting it as a crash and runs the unpair cleanup).
_unpaired_detected = False


def _request_unpaired_stop() -> None:
    """Flag that the running agent has been unpaired and should exit accordingly."""
    global _unpaired_detected
    _unpaired_detected = True


def _consume_unpaired_stop() -> bool:
    """Return and clear the unpaired flag."""
    global _unpaired_detected
    detected = _unpaired_detected
    _unpaired_detected = False
    return detected


# Set when a `restart_agent` command has been acknowledged so the graceful
# shutdown ends with RESTART_AGENT_EXIT_CODE (the Electron supervisor respawns).
_restart_requested = False


def _clean_shutdown_marker_path(config: Optional[Dict[str, Any]] = None) -> str:
    r"""Return the path to the clean-shutdown marker file.

    Stored in the centralized ProgramData\\Homepot directory on Windows and in
    the app-private files directory on Android so both the agent and the
    support bundle can access it.
    """
    android_files_dir = get_android_files_dir()
    if android_files_dir is not None:
        return str(android_files_dir / "clean-shutdown.marker")
    if is_android():
        from homepot.agent.identity import identity_dir

        return str(identity_dir() / "clean-shutdown.marker")
    if sys.platform == "win32":
        base = os.environ.get("PROGRAMDATA", r"C:\\ProgramData")
    else:
        base = os.path.expanduser("~")
    return os.path.join(base, "Homepot", "clean-shutdown.marker")


def _request_agent_restart() -> None:
    """Flag that the running agent process should exit with the restart code."""
    global _restart_requested
    _restart_requested = True


def _consume_restart_request() -> bool:
    """Return and clear the restart flag."""
    global _restart_requested
    requested = _restart_requested
    _restart_requested = False
    return requested


def install_wake_signal_handler(loop: asyncio.AbstractEventLoop) -> bool:
    """Install a SIGUSR1 handler that wakes heartbeat/command loops.

    The Electron User App sends SIGUSR1 after the host resumes from sleep or a
    network interface changes. The wake callback resets stale HTTP connections
    and wakes heartbeat, command-poll, and retry-flush loops immediately on
    desktop POSIX hosts (macOS/Linux). Returns False on platforms without
    SIGUSR1 support or when the loop cannot register the handler (Windows).
    """
    sigusr1 = getattr(signal, "SIGUSR1", None)
    if sigusr1 is None:
        return False
    try:
        loop.add_signal_handler(sigusr1, request_push_wake)
    except (NotImplementedError, RuntimeError, ValueError):
        return False
    return True


def _resolve_lifecycle_result() -> AgentLifecycleResult:
    """Return the typed reason the stopped runtime is ending."""
    restart_requested = _consume_restart_request()
    unpaired_detected = _consume_unpaired_stop()
    if restart_requested:
        return AgentLifecycleResult.RESTART_REQUESTED
    if unpaired_detected:
        return AgentLifecycleResult.UNPAIRED
    return AgentLifecycleResult.STOPPED


def _record_task_activity(task_name: str) -> None:
    """Record that a background task completed a successful cycle."""
    _TASK_LAST_ACTIVITY[task_name] = time.monotonic()


def _get_stale_tasks(threshold_multiplier: float = 2.0) -> List[str]:
    """Return names of tasks that haven't completed in threshold_multiplier × their interval."""
    # Default intervals (seconds) for each task
    task_intervals: Dict[str, int] = {
        "heartbeat": 30,
        "telemetry": 30,
        "live_logs": 30,
        "retry_flush": 60,
        "alerts": 30,
        "command_poll": 60,
        "security": 900,
    }
    stale = []
    now = time.monotonic()
    for task_name, interval in task_intervals.items():
        last = _TASK_LAST_ACTIVITY.get(task_name)
        if last is not None and (now - last) > (interval * threshold_multiplier):
            stale.append(task_name)
    return stale


def _restart_count_file() -> Path:
    """Return the path to the persisted restart counter file."""
    try:
        from homepot.agent.identity import identity_dir

        return identity_dir() / ".agent_restart_count"
    except Exception:
        return Path.home() / ".homepot" / ".agent_restart_count"


def _read_restart_count() -> int:
    """Read the persisted restart counter, defaulting to 0."""
    try:
        path = _restart_count_file()
        if path.exists():
            return int(path.read_text().strip())
    except (ValueError, OSError):
        pass
    return 0


def _increment_restart_count() -> int:
    """Increment and persist the restart counter. Returns the new value."""
    count = _read_restart_count() + 1
    try:
        path = _restart_count_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(count))
    except OSError:
        pass
    return count


def _windows_machine_config_path() -> Optional[Path]:
    r"""Return the machine-wide Windows agent config path, or ``None`` elsewhere.

    The User App writes the agent identity to ``%PROGRAMDATA%\\Homepot\\agent``
    so a Windows service running as SYSTEM can read it at boot, before any user
    logs in. This lets ``load_agent_config`` fall back to that location when no
    ``HOMEPOT_AGENT_CONFIG`` is set.
    """
    if sys.platform != "win32":
        return None
    program_data = os.environ.get("PROGRAMDATA")
    if not program_data:
        return None
    return Path(program_data) / "Homepot" / "agent" / "agent-config.json"


def load_agent_config() -> Dict[str, Any]:
    """Load and validate the agent configuration JSON file.

    Reads the default bundled config (or ``$HOMEPOT_AGENT_CONFIG``) and
    overlays values from credential storage (``backend_url``, ``api_key``,
    ``site_id``) so that provisioned settings always win. On Windows, when no
    env var is set, the machine-wide config under ``%PROGRAMDATA%`` is preferred
    over the bundled default so a service and the User App share one identity.
    On Android, the native config path and overlay are used instead of
    repo-checkout paths, and runtime state lives in the native app-private
    files directory.
    """
    android = is_android()
    config_path_str = os.environ.get("HOMEPOT_AGENT_CONFIG")
    native_config_path = get_android_config_path() if android else None
    config_path: Optional[Path]
    if config_path_str:
        config_path = Path(config_path_str)
    elif native_config_path is not None:
        config_path = native_config_path
    elif android:
        # Android uses the native config path/overlay and code defaults; never
        # a repo-checkout or bundled desktop agent-config.json.
        config_path = None
    else:
        machine_config = _windows_machine_config_path()
        if machine_config is not None and machine_config.exists():
            config_path = machine_config
        else:
            config_path = Path(__file__).parent / "agent-config.json"

    if config_path is not None and config_path.exists():
        with config_path.open("r", encoding="utf-8") as f:
            data = cast(Dict[str, Any], json.load(f))
    elif android:
        data = {}
    else:
        assert config_path is not None
        with config_path.open("r", encoding="utf-8") as f:
            data = cast(Dict[str, Any], json.load(f))

    if android:
        native_overlay = get_android_config()
        if native_overlay:
            data.update(native_overlay)

    # Overlay provisioned values from credential storage
    cred = create_credential_storage()
    if cred.is_provisioned():
        backend_url = cred.get_backend_url()
        if backend_url:
            data["backend_url"] = idna_encode_url(backend_url)
        if cred.get_api_key():
            data["api_key"] = cred.get_api_key()
        if cred.get_device_id():
            data["device_id"] = cred.get_device_id()
        site_id = cred.get_metadata("site_id")
        if site_id:
            data["site_id"] = site_id
        device_name = cred.get_metadata("device_name")
        if device_name:
            data["device_name"] = device_name
        device_type = cred.get_metadata("device_type")
        if device_type:
            data["device_type"] = device_type
        os_details = cred.get_metadata("os_details")
        if os_details:
            data["os_details"] = os_details
        device_token = (
            cred.get_metadata("device_token")
            or cred.get_metadata("push_token")
            or cred.get_metadata("fcm_token")
        )
        if device_token:
            data["device_token"] = device_token

    # Python on Android/Termux reports Linux. Persisted non-Android details
    # would derive the Linux capability map (including root_access) and the
    # wrong push channel, so correct the identity on Android hosts. When the
    # native host supplies Build.VERSION.RELEASE it is authoritative even over
    # an older persisted Android version string.
    if android:
        if get_android_release():
            data["os_details"] = ensure_android_os_details(None)
        else:
            current_os_details = data.get("os_details")
            if not looks_like_android(current_os_details):
                data["os_details"] = ensure_android_os_details(current_os_details)

    # CLI --backend-url or HOMEPOT_BACKEND_URL env var trump everything
    env_backend_url = os.environ.get("HOMEPOT_BACKEND_URL")
    if env_backend_url:
        data["backend_url"] = idna_encode_url(env_backend_url)

    data.setdefault("heartbeat_interval_seconds", 30)
    data.setdefault("telemetry_interval_seconds", 30)
    data.setdefault("alerts_enabled", True)
    data.setdefault("alerts_interval_seconds", 30)
    data.setdefault("alert_thresholds", None)
    data.setdefault("live_log_interval_seconds", 30)
    data.setdefault("retry_flush_interval_seconds", 60)
    data.setdefault("command_poll_interval_seconds", 60)
    data.setdefault("security_checks_enabled", True)
    data.setdefault("security_interval_seconds", 900)
    data.setdefault("security_slow_every_cycles", 4)
    data.setdefault("ipc_enabled", not android)
    # Which consumer executes routed commands: "ipc" (standalone non-root agent
    # hands everything to the IPC/privileged consumer) or "app" (Windows service:
    # the SYSTEM agent runs OS commands itself and only hands update_app /
    # rollback_app / notify_user to the Electron app).
    data.setdefault("command_consumer", "ipc")
    data.setdefault("ipc_host", "127.0.0.1")
    data.setdefault("ipc_port", 8765)
    data.setdefault("log_level", "INFO")
    data.setdefault("log_max_bytes", 10 * 1024 * 1024)
    data.setdefault("log_backup_count", 5)
    data.setdefault("watchdog_enabled", True)
    data.setdefault("watchdog_interval_seconds", 10)
    data.setdefault("shutdown_timeout_seconds", 30)
    data.setdefault(
        "pos_signals_source",
        None,  # Inert until a data-source agreement and source validation exist
    )
    data.setdefault("submission_log_path", None)

    # One device-side home for sensitivity thresholds (see utils/alerts.py).
    from homepot.agent.utils.alerts import configure_alert_thresholds

    configure_alert_thresholds(data.get("alert_thresholds"))

    # Agent timeouts (OS commands and HTTP), see utils/timeouts.py.
    configure_timeouts(data.get("timeouts"))

    # Default the rotating log file and submission log to the centralized
    # Homepot data directory so logs are not scattered across the app
    # installation directory and support bundles collect them on every desktop
    # OS. Windows uses ProgramData; Linux/macOS use ~/Homepot. Android paths
    # take precedence below.
    if not android:
        if sys.platform == "win32":
            _data_dir = (
                Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Homepot"
            )
        else:
            _data_dir = Path.home() / "Homepot"
        if not data.get("log_file"):
            data["log_file"] = str(_data_dir / "logs" / "agent.log")
        if not data.get("submission_log_path"):
            data["submission_log_path"] = str(_data_dir / "submissions.jsonl")

    # On Android all runtime state stays under the app-private files directory
    # supplied by the native host (never ~/.homepot or repo-relative paths).
    if android:
        files_dir = get_android_files_dir()
        if files_dir is None:
            from homepot.agent.identity import identity_dir

            files_dir = identity_dir()
        if not data.get("log_file"):
            data["log_file"] = str(files_dir / "logs" / "agent.log")
        if not data.get("submission_log_path"):
            data["submission_log_path"] = str(files_dir / "submissions.jsonl")

    return data


def get_auth_headers(config: Dict[str, Any]) -> Dict[str, str]:
    """Build the device credential headers required by agent endpoints."""
    return {
        "X-Device-ID": str(config["device_id"]),
        "X-API-Key": str(config["api_key"]),
    }


def _record_submission(
    submission_log: Optional[SubmissionLog],
    url: str,
    payload: Dict[str, Any],
    status_code: Optional[int],
    accepted: bool,
) -> None:
    """Append a submission attempt to the optional submission log."""
    if submission_log is None:
        return
    sample_timestamp = None
    if isinstance(payload, dict):
        sample_timestamp = payload.get("timestamp")
    submission_log.append(
        endpoint=url,
        status_code=status_code,
        payload_timestamp=(
            str(sample_timestamp) if sample_timestamp is not None else None
        ),
        accepted=accepted,
    )


async def post_json(
    client: httpx.AsyncClient,
    url: str,
    payload: Dict[str, Any],
    headers: Dict[str, str],
    *,
    submission_log: Optional[SubmissionLog] = None,
    timeout: float = 10.0,
    method: str = "POST",
) -> bool:
    """Send JSON payload to backend and return True on HTTP success.

    Defaults to ``POST``; pass ``method="PUT"`` for endpoints that require it
    (e.g. ``PUT /api/v1/devices/{command_id}/status``).  When ``submission_log``
    is provided, the attempt (endpoint, payload sample timestamp, HTTP status,
    and acceptance) is appended to the agent submission log so PF-01 ingestion
    success can be computed.

    Raises ``DeviceRemovedError``/``PermanentDeliveryError`` for permanent
    (non-retryable) HTTP statuses (401/403/404/409) so callers stop retrying,
    and ``DeviceSuspendedError`` for **423 Locked** so callers pause and resume
    automatically once the device is un-suspended.
    """
    accepted = False
    status_code: Optional[int] = None
    try:
        response = await client.request(
            method.upper(),
            url,
            json=payload,
            headers=headers,
            timeout=timeout,
        )
        response.raise_for_status()
        accepted = True
        status_code = response.status_code
    except httpx.HTTPStatusError as e:
        status_code = e.response.status_code
        err = classify_status(url, status_code)
        if err is not None:
            if isinstance(err, DeviceSuspendedError):
                logger.info(
                    "%s paused url=%s status=%s (device suspended)",
                    method.upper(),
                    url,
                    status_code,
                )
            else:
                logger.error(
                    "%s permanent failure url=%s status=%s",
                    method.upper(),
                    url,
                    status_code,
                )
            _record_submission(submission_log, url, payload, status_code, False)
            raise err
        logger.warning("%s failed url=%s status=%s", method.upper(), url, status_code)
    except Exception as e:
        logger.warning("%s failed url=%s error=%s", method.upper(), url, e)

    _record_submission(submission_log, url, payload, status_code, accepted)
    return accepted


async def post_json_parsed(
    client: httpx.AsyncClient,
    url: str,
    payload: Dict[str, Any],
    headers: Dict[str, str],
    *,
    submission_log: Optional[SubmissionLog] = None,
    timeout: float = 10.0,
    method: str = "POST",
) -> Optional[Dict[str, Any]]:
    """POST JSON and return the parsed response body on HTTP success.

    Like ``post_json`` but returns the decoded JSON dict (e.g. so the caller
    can read a backend-issued id) instead of a boolean; ``None`` signals a
    failed request or an unparseable response.  ``submission_log`` recording
    behaves identically to ``post_json``.
    """
    accepted = False
    status_code: Optional[int] = None
    body: Optional[Dict[str, Any]] = None
    try:
        response = await client.request(
            method.upper(),
            url,
            json=payload,
            headers=headers,
            timeout=timeout,
        )
        response.raise_for_status()
        accepted = True
        status_code = response.status_code
        parsed = response.json()
        body = parsed if isinstance(parsed, dict) else None
    except httpx.HTTPStatusError as e:
        status_code = e.response.status_code
        err = classify_status(url, status_code)
        if err is not None:
            if isinstance(err, DeviceSuspendedError):
                logger.info(
                    "%s paused url=%s status=%s (device suspended)",
                    method.upper(),
                    url,
                    status_code,
                )
            else:
                logger.error(
                    "%s permanent failure url=%s status=%s",
                    method.upper(),
                    url,
                    status_code,
                )
            _record_submission(submission_log, url, payload, status_code, False)
            raise err
        logger.warning("%s failed url=%s status=%s", method.upper(), url, status_code)
    except Exception as e:
        logger.warning("%s failed url=%s error=%s", method.upper(), url, e)

    _record_submission(submission_log, url, payload, status_code, accepted)
    return body


async def get_json(
    client: httpx.AsyncClient,
    url: str,
    headers: Dict[str, str],
) -> Any:
    """Send GET request to backend and return parsed JSON on success, or ``None``.

    Raises ``DeviceRemovedError``/``PermanentDeliveryError`` for permanent
    (non-retryable) HTTP statuses (401/403/404/409), and
    ``DeviceSuspendedError`` for **423 Locked** (recoverable).
    """
    try:
        response = await client.get(
            url, headers=headers, timeout=agent_timeout("http_seconds")
        )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as e:
        status_code = e.response.status_code
        err = classify_status(url, status_code)
        if err is not None:
            if isinstance(err, DeviceSuspendedError):
                logger.info(
                    "GET paused url=%s status=%s (device suspended)", url, status_code
                )
            else:
                logger.error("GET permanent failure url=%s status=%s", url, status_code)
            raise err
        logger.warning("GET failed url=%s status=%s", url, status_code)
        return None
    except Exception as e:
        logger.warning("GET failed url=%s error=%s", url, e)
        return None


async def update_command_status(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    command_id: str,
    status: str,
    result: Optional[Dict[str, Any]] = None,
) -> bool:
    """Report command execution result back to the backend.

    Sends ``PUT /api/v1/devices/{command_id}/status`` with the given status
    and optional result dict.  Returns ``True`` on success.
    """
    url = f"{config['backend_url'].rstrip('/')}/api/v1/devices/{command_id}/status"
    payload = build_status_update_payload(command_id, status, result)
    return await post_json(client, url, payload, get_auth_headers(config), method="PUT")


async def ack_command_backend(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    device_id: str,
    command_id: str,
) -> bool:
    """Acknowledge a command to the backend, transitioning it from PENDING to SENT.

    Sends ``POST /api/v1/devices/{device_id}/commands/{command_id}/ack``.
    Returns ``True`` on success.
    """
    url = (
        f"{config['backend_url'].rstrip('/')}/api/v1/devices/"
        f"{device_id}/commands/{command_id}/ack"
    )
    try:
        response = await client.post(
            url, headers=get_auth_headers(config), timeout=agent_timeout("http_seconds")
        )
        response.raise_for_status()
        return True
    except httpx.HTTPStatusError as e:
        status_code = e.response.status_code
        err = classify_status(url, status_code)
        if err is not None:
            if isinstance(err, DeviceSuspendedError):
                logger.info(
                    "ACK paused url=%s status=%s (device suspended)", url, status_code
                )
            else:
                logger.error("ACK permanent failure url=%s status=%s", url, status_code)
            raise err
        logger.warning("ACK failed url=%s status=%s", url, status_code)
        return False
    except Exception as e:
        logger.warning("ACK failed url=%s error=%s", url, e)
        return False


def _fmt_bytes_per_second(bytes_s: Optional[float]) -> Optional[str]:
    """Format a byte-per-second throughput as a short human-readable string."""
    if bytes_s is None:
        return None
    if bytes_s >= 1e6:
        return f"{bytes_s / 1e6:.1f}MB/s"
    if bytes_s >= 1e3:
        return f"{bytes_s / 1e3:.0f}KB/s"
    return f"{bytes_s:.0f}B/s"


async def _report_status_to_live_logs(
    client: httpx.AsyncClient, config: Dict[str, Any], report: Dict[str, Any]
) -> None:
    """Report a status snapshot to Live Logs via ``POST /api/v1/agent/logs``."""
    message = "Status report: ONLINE"
    battery = report.get("battery_percent")
    if battery is not None:
        charging = " (charging)" if report.get("battery_charging") else ""
        message += f" | bat {battery}%{charging}"

    # Network connection info
    conn_type = report.get("network_connection_type")
    if conn_type:
        ssid = report.get("network_ssid")
        if conn_type == "wifi" and ssid:
            message += f" | net wifi ({ssid})"
        else:
            message += f" | net {conn_type}"

    # Network throughput (download / upload)
    download = _fmt_bytes_per_second(report.get("network_download_bytes_s"))
    upload = _fmt_bytes_per_second(report.get("network_upload_bytes_s"))
    if download or upload:
        message += f" | down {download or '0'} up {upload or '0'}"

    # Wi-Fi signal strength
    signal_dbm = report.get("wifi_signal_dbm")
    if signal_dbm is not None:
        message += f" | wifi {signal_dbm}dBm"

    # Active connections
    active_connections = report.get("active_connections")
    if active_connections is not None:
        message += f" | {active_connections} conns"

    # Temperature info
    cpu_temp = report.get("cpu_temp_c")
    sys_temp = report.get("system_temp_c")
    gpu_temp = report.get("gpu_temp_c")
    if cpu_temp is not None:
        message += f" | cpu {cpu_temp}C"
    elif sys_temp is not None:
        message += f" | sys {sys_temp}C"
    if gpu_temp is not None:
        message += f" | gpu {gpu_temp}C"

    # CPU speed
    cpu_speed = report.get("cpu_speed_mhz")
    if cpu_speed is not None:
        message += f" | {cpu_speed / 1000:.1f}GHz"
    payload = {
        "device_id": config["device_id"],
        "level": "info",
        "category": "status",
        "message": message,
        "timestamp": report.get("timestamp"),
    }
    url = f"{config['backend_url'].rstrip('/')}/api/v1/agent/logs"
    try:
        response = await client.post(
            url, json=payload, headers=get_auth_headers(config)
        )
        response.raise_for_status()
        logger.info(
            "Status report posted to Live Logs for device=%s", config["device_id"]
        )
    except httpx.HTTPStatusError as e:
        status_code = e.response.status_code
        err = classify_status(url, status_code)
        if err is not None:
            raise err
        logger.warning("Status log post failed url=%s status=%s", url, status_code)
    except Exception as e:
        logger.warning("Status log post failed url=%s error=%s", url, e)


def _status_retry_item(
    config: Dict[str, Any],
    command_id: str,
    status: str,
    result: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Build a retry-queue item for a command status report."""
    return {
        "url": (
            f"{config['backend_url'].rstrip('/')}"
            f"/api/v1/devices/{command_id}/status"
        ),
        "payload": build_status_update_payload(command_id, status, result),
        "method": "PUT",
    }


def _enqueue_status_retry(
    retry_queue: Optional[RetryQueue],
    config: Dict[str, Any],
    command_id: str,
    status: str,
    result: Optional[Dict[str, Any]],
) -> None:
    """Queue a failed command status report for retry when a queue is present."""
    if retry_queue is None:
        return
    retry_queue.enqueue(_status_retry_item(config, command_id, status, result))


def _record_command_entry(
    journal: Optional[CommandJournal],
    command_id: str,
    command_type: str,
    status: str,
    result: Optional[Dict[str, Any]] = None,
    *,
    deferred: bool = False,
    routed: bool = False,
    acked: bool = False,
    reported: bool = False,
) -> Dict[str, Any]:
    """Persist a command result when a journal is available and return it."""
    if journal is not None:
        return journal.record(
            command_id,
            command_type,
            status,
            result,
            deferred=deferred,
            routed=routed,
            acked=acked,
            reported=reported,
        )
    return {
        "command_id": command_id,
        "command_type": command_type,
        "status": status,
        "result": result,
        "acked": bool(acked),
        "reported": bool(reported),
        "deferred": bool(deferred),
        "routed": bool(routed),
    }


async def _attempt_command_ack(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    device_id: str,
    command_id: str,
    entry: Dict[str, Any],
    journal: Optional[CommandJournal],
) -> bool:
    """Best-effort ACK after local execution; terminal status supersedes it."""
    if entry.get("acked"):
        return True
    acked = await ack_command_backend(client, config, device_id, command_id)
    if acked:
        entry["acked"] = True
        if journal is not None:
            journal.mark_acked(command_id)
        return True
    # Do not queue a separate ACK retry: the result report below is the
    # authoritative terminal transition. A delayed ACK could otherwise regress
    # a completed command back to SENT.
    logger.warning(
        "Command ACK failed id=%s; keeping local result for status report",
        command_id,
    )
    return False


async def _deliver_recorded_command(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    device_id: str,
    retry_queue: Optional[RetryQueue],
    journal: Optional[CommandJournal],
    entry: Dict[str, Any],
    *,
    attempt_ack: bool = True,
) -> bool:
    """Deliver an already-recorded command result without re-executing it."""
    command_id = str(entry.get("command_id") or "")
    if not command_id:
        return False
    if entry.get("reported"):
        return True
    if attempt_ack and not entry.get("acked"):
        await _attempt_command_ack(
            client, config, device_id, command_id, entry, journal
        )
    if entry.get("routed") or entry.get("deferred"):
        return False
    status = str(entry.get("status") or "failed")
    result = entry.get("result")
    try:
        ok = await update_command_status(client, config, command_id, status, result)
    except DeviceSuspendedError:
        _enqueue_status_retry(retry_queue, config, command_id, status, result)
        raise
    if ok:
        entry["reported"] = True
        if journal is not None:
            journal.mark_reported(command_id)
        return True
    logger.warning(
        "Command status report failed id=%s status=%s; queued for retry",
        command_id,
        status,
    )
    _enqueue_status_retry(retry_queue, config, command_id, status, result)
    return False


async def _flush_command_journal(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    device_id: str,
    retry_queue: Optional[RetryQueue],
    journal: Optional[CommandJournal],
) -> None:
    """Report any persisted results left unreported by a previous process."""
    if journal is None:
        return
    for entry in journal.entries():
        if entry.get("reported") or entry.get("routed") or entry.get("deferred"):
            continue
        command_id = str(entry.get("command_id") or "")
        if not command_id:
            continue
        try:
            logger.info(
                "Flushing unreported command result id=%s status=%s",
                command_id,
                entry.get("status"),
            )
            await _deliver_recorded_command(
                client,
                config,
                device_id,
                retry_queue,
                journal,
                entry,
                attempt_ack=True,
            )
        except (DeviceSuspendedError, DeviceRemovedError):
            raise
        except PermanentDeliveryError as exc:
            logger.warning(
                "Dropping persisted command result after permanent failure: %s",
                exc,
            )
            journal.mark_reported(command_id)


async def _reject_command_permission(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    device_id: str,
    retry_queue: Optional[RetryQueue],
    command_journal: Optional[CommandJournal],
    command_id: str,
    command_type: str,
    reason: str,
) -> None:
    """Record and report a command rejected by the permission gate."""
    logger.warning(
        "Command rejected before execution id=%s type=%s reason=%s",
        command_id,
        command_type,
        reason,
    )
    try:
        from homepot.agent.utils.event_reporter import emit_audit_event

        await emit_audit_event(
            client,
            config,
            event_type="command_permission_denied",
            description=(
                f"Command '{command_type}' rejected by permission gate: {reason}"
            ),
            metadata={
                "command_id": command_id,
                "command_type": command_type,
                "reason": reason,
            },
        )
    except Exception:  # noqa: BLE001 - audit must never block the denial
        pass
    entry = _record_command_entry(
        command_journal,
        command_id,
        command_type,
        "failed",
        {"error": reason},
        acked=True,
    )
    await _deliver_recorded_command(
        client,
        config,
        device_id,
        retry_queue,
        command_journal,
        entry,
        attempt_ack=False,
    )


async def pending_commands_loop(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    retry_queue: RetryQueue,
    ipc_server: Server | None,
    wake_event: asyncio.Event,
    shutdown_event: asyncio.Event,
    command_journal: Optional[CommandJournal] = None,
) -> None:
    """Poll for pending commands, execute or route them, and report results.

    Commands are executed (or routed to IPC) only after the permission gate,
    and their result is persisted to the durable command journal before any
    ACK or status report is attempted. Re-polling a command that is already in
    the journal skips execution and only retries delivery. This implements the
    at-most-once semantics in ``docs/adr/0001-command-delivery-semantics.md``
    and removes the ACK-failure execution strand.
    """
    url = f"{config['backend_url'].rstrip('/')}/api/v1/devices/pending"
    interval = int(config["command_poll_interval_seconds"])
    device_id = str(config["device_id"])
    ipc_available = ipc_server is not None
    command_consumer = str(config.get("command_consumer", "ipc"))
    cached_permissions: Optional[Dict[str, bool]] = None
    flush_journal = command_journal is not None
    while True:
        try:
            if flush_journal:
                await _flush_command_journal(
                    client, config, device_id, retry_queue, command_journal
                )
                flush_journal = False

            # Refresh permission cache on each poll cycle
            headers = get_auth_headers(config)
            fresh_perms = await fetch_device_permissions(client, config, headers)
            if fresh_perms is not None:
                # Detect permission changes
                if cached_permissions is not None and fresh_perms != cached_permissions:
                    try:
                        from homepot.agent.utils.event_reporter import (
                            emit_audit_event,
                        )

                        changed = {
                            k: (cached_permissions.get(k), fresh_perms.get(k))
                            for k in set(cached_permissions) | set(fresh_perms)
                            if cached_permissions.get(k) != fresh_perms.get(k)
                        }
                        await emit_audit_event(
                            client,
                            config,
                            event_type="permission_changed",
                            description=f"Device permissions changed: {changed}",
                            metadata={"changes": changed},
                        )
                    except Exception:
                        pass
                cached_permissions = fresh_perms
                # Keep the local OS elevation layer in step with the backend
                # grants: repaired while root_access is granted, retained after
                # a revoke so the device stays connected and can be re-granted
                # without another OS prompt. Android has no elevation layer.
                if not is_android():
                    from homepot.agent.utils.elevation import sync_os_elevation

                    try:
                        sync_os_elevation(cached_permissions)
                    except Exception as e:
                        logger.warning("OS elevation sync failed: %s", e)

            _record_task_activity("command_poll")
            data = await get_json(client, url, headers)
            commands = parse_pending_commands(data)
            for command in commands:
                cid = str(command.get("command_id", "") or "")
                cmd_type = str(command.get("command_type") or "")
                if cmd_type == "request_permission" or not cid:
                    continue

                recorded = (
                    command_journal.get(cid) if command_journal is not None else None
                )
                if recorded is not None:
                    logger.info(
                        "Skipping already-recorded command id=%s status=%s",
                        cid,
                        recorded.get("status"),
                    )
                    await _deliver_recorded_command(
                        client,
                        config,
                        device_id,
                        retry_queue,
                        command_journal,
                        recorded,
                        attempt_ack=True,
                    )
                    continue

                # 1. Permission gate before execution
                from homepot.agent.utils.command_poller import _check_permission

                denial = _check_permission(
                    cmd_type,
                    cached_permissions,
                    command.get("payload"),
                )
                if denial is not None:
                    await _reject_command_permission(
                        client,
                        config,
                        device_id,
                        retry_queue,
                        command_journal,
                        cid,
                        cmd_type,
                        denial,
                    )
                    continue

                # 1b. Shell commands revalidate the live Manage grant right
                # before execution. A revoked grant or unreachable backend must
                # fail closed rather than executing on stale cached permissions.
                if cmd_type in _SHELL_COMMAND_TYPES:
                    revalidated_perms = await fetch_device_permissions(
                        client, config, headers
                    )
                    if revalidated_perms is None:
                        await _reject_command_permission(
                            client,
                            config,
                            device_id,
                            retry_queue,
                            command_journal,
                            cid,
                            cmd_type,
                            (
                                f"Permission revalidation failed for '{cmd_type}': "
                                "current Manage grant could not be confirmed"
                            ),
                        )
                        continue
                    cached_permissions = revalidated_perms
                    if not is_android():
                        from homepot.agent.utils.elevation import sync_os_elevation

                        try:
                            sync_os_elevation(cached_permissions)
                        except Exception as e:  # noqa: BLE001
                            logger.warning("OS elevation sync failed: %s", e)
                    revalidation_denial = _check_permission(
                        cmd_type,
                        cached_permissions,
                        command.get("payload"),
                    )
                    if revalidation_denial is not None:
                        await _reject_command_permission(
                            client,
                            config,
                            device_id,
                            retry_queue,
                            command_journal,
                            cid,
                            cmd_type,
                            (
                                f"Permission revalidation rejected '{cmd_type}': "
                                f"{revalidation_denial}"
                            ),
                        )
                        continue

                # 2. Route to IPC or execute locally before ACK/report
                if ipc_available and should_route_command_to_ipc(
                    cmd_type, command_consumer
                ):
                    app = cast(Any, ipc_server.config.app)  # type: ignore[union-attr]
                    push_pending_command(app, command)
                    entry = _record_command_entry(
                        command_journal,
                        cid,
                        cmd_type,
                        "sent",
                        None,
                        routed=True,
                    )
                    await _deliver_recorded_command(
                        client,
                        config,
                        device_id,
                        retry_queue,
                        command_journal,
                        entry,
                        attempt_ack=True,
                    )
                    continue

                result: Dict[str, Any]
                if cmd_type == "status_request":
                    report = build_status_report(config)
                    result = {
                        "command_id": cid,
                        "status": "completed",
                        "result": report,
                    }
                else:
                    try:
                        result = process_command(command, cached_permissions)
                        # For collect_support_bundle, upload the zip to the
                        # backend so technicians can download it centrally.
                        if (
                            cmd_type == "collect_support_bundle"
                            and isinstance(result, dict)
                            and result.get("status") == "completed"
                        ):
                            res: Any = result.get("result", {})
                            zip_path = (
                                res.get("path") if isinstance(res, dict) else None
                            )
                            if zip_path and os.path.exists(zip_path):
                                try:
                                    upload_url = (
                                        f"{config['backend_url'].rstrip('/')}"
                                        f"/api/v1/devices/{device_id}/support-bundle"
                                    )
                                    headers = get_auth_headers(config)
                                    with open(zip_path, "rb") as fh:
                                        files = {
                                            "file": (
                                                os.path.basename(zip_path),
                                                fh,
                                                "application/zip",
                                            )
                                        }
                                        data = {"command_id": cid}
                                        resp = await client.post(
                                            upload_url,
                                            headers=headers,
                                            files=files,
                                            data=data,
                                            timeout=agent_timeout(
                                                "http_upload_seconds"
                                            ),
                                        )
                                    if resp.status_code == 200:
                                        upload_info = resp.json()
                                        res["download_url"] = upload_info.get(
                                            "download_url"
                                        )
                                        res["bundle_id"] = upload_info.get("bundle_id")
                                        result["result"] = res
                                        logger.info(
                                            "Support bundle uploaded: %s",
                                            upload_info.get("download_url"),
                                        )
                                    else:
                                        logger.warning(
                                            "Support bundle upload failed: HTTP %d",
                                            resp.status_code,
                                        )
                                except Exception as exc:  # noqa: BLE001
                                    logger.warning(
                                        "Support bundle upload failed: %s", exc
                                    )
                        # Emit command execution event to Live Logs
                        try:
                            from homepot.agent.utils.event_reporter import (
                                emit_log_event,
                            )

                            cmd_status = result.get("status", "unknown")
                            level = (
                                "error" if cmd_status in ("failed", "error") else "info"
                            )
                            await emit_log_event(
                                client,
                                config,
                                level=level,
                                category="command",
                                message=(
                                    f"Command {cmd_status}: {cmd_type} "
                                    f"({str(cid)[:8]})"
                                ),
                                context={
                                    "command_id": cid,
                                    "command_type": cmd_type,
                                    "status": cmd_status,
                                },
                            )
                        except Exception:
                            pass
                    except Exception as exc:
                        logger.error(
                            "Command %s failed to execute: %s",
                            cid,
                            exc,
                            exc_info=True,
                        )
                        result = {
                            "command_id": cid,
                            "status": "failed",
                            "result": {"error": f"Execution error: {exc}"},
                        }

                # Persist the result before ACK/status network I/O. This is
                # the at-most-once commit point and the recovery source after
                # process death or device reboot.
                deferred = bool(result.get("deferred"))
                entry = _record_command_entry(
                    command_journal,
                    cid,
                    cmd_type,
                    str(result.get("status") or "failed"),
                    result.get("result"),
                    deferred=deferred,
                )
                await _deliver_recorded_command(
                    client,
                    config,
                    device_id,
                    retry_queue,
                    command_journal,
                    entry,
                    attempt_ack=True,
                )

                if cmd_type == "status_request" and result.get("result"):
                    await _report_status_to_live_logs(client, config, result["result"])
                if cmd_type == "restart_agent":
                    # The result is persisted and reported (or queued for
                    # retry); now trigger a graceful shutdown that ends with
                    # the reserved exit code so the supervisor respawns it.
                    logger.info("restart_agent: acknowledged; requesting agent restart")
                    _request_agent_restart()
                    shutdown_event.set()
                    return
                if cmd_type == "update_app":
                    # Android update results are deferred/acknowledged until
                    # the installer receiver reports terminal status, so never
                    # signal on a failed result.
                    if result.get("status") in {"completed", "sent"}:
                        logger.info(
                            "update_app: acknowledged; signaling host supervisor"
                        )
                        _emit_app_action_request(
                            "update_app", command.get("command_id")
                        )
                if cmd_type == "rollback_app":
                    # Same channel as update_app, but the supervisor switches
                    # to the `previous` update channel and allows a downgrade.
                    if result.get("status") in {"completed", "sent"}:
                        logger.info(
                            "rollback_app: acknowledged; signaling host supervisor"
                        )
                        _emit_app_action_request(
                            "rollback_app", command.get("command_id")
                        )
        except DeviceSuspendedError as e:
            logger.info("Pending commands paused: device suspended (%s)", e)
        except DeviceRemovedError as e:
            logger.error(
                "Pending commands loop: device removed from backend (%s); stopping", e
            )
            _request_unpaired_stop()
            return
        except PermanentDeliveryError as e:
            logger.warning(
                "Pending commands: dropped command after permanent failure (%s)", e
            )
        except Exception as e:
            logger.error("Pending commands loop error: %s", e, exc_info=True)
        # Wait for the next poll interval, but wake early when a push
        # notification signals that commands are waiting (see PushWakeupListener).
        try:
            await asyncio.wait_for(wake_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass
        wake_event.clear()


async def command_result_loop(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    retry_queue: RetryQueue,
    ipc_server: Server | None,
    command_journal: Optional[CommandJournal] = None,
) -> None:
    """Pick up command results submitted by the real device via IPC and forward to backend.

    Polls the IPC result store at a fixed interval and submits each result
    via ``PUT /api/v1/devices/{command_id}/status``. When a journal is
    configured the result is persisted before the network write.
    """
    interval = int(config.get("command_poll_interval_seconds", 60))
    device_id = str(config.get("device_id", ""))
    while True:
        try:
            if ipc_server is not None:
                app = ipc_server.config.app  # type: ignore[arg-type]
                while True:
                    cid, result = _pop_next_result(app)
                    if cid is None or result is None:
                        break
                    if command_journal is not None:
                        existing = command_journal.get(cid)
                        command_type = (
                            str(existing.get("command_type") or "ipc")
                            if existing is not None
                            else "ipc"
                        )
                        entry = command_journal.record(
                            cid,
                            command_type,
                            str(result.get("status") or "failed"),
                            result.get("result"),
                            acked=(
                                bool(existing.get("acked"))
                                if existing is not None
                                else False
                            ),
                            reported=False,
                        )
                        await _deliver_recorded_command(
                            client,
                            config,
                            device_id,
                            retry_queue,
                            command_journal,
                            entry,
                            attempt_ack=True,
                        )
                        continue
                    ok = await update_command_status(
                        client,
                        config,
                        cid,
                        result["status"],
                        result.get("result"),
                    )
                    if not ok:
                        _enqueue_status_retry(
                            retry_queue,
                            config,
                            cid,
                            result["status"],
                            result.get("result"),
                        )
        except DeviceSuspendedError as e:
            logger.info("Command results paused: device suspended (%s)", e)
        except DeviceRemovedError as e:
            logger.error(
                "Command result loop: device removed from backend (%s); stopping", e
            )
            _request_unpaired_stop()
            return
        except PermanentDeliveryError as e:
            logger.warning("Command result dropped after permanent failure (%s)", e)
        except Exception as e:
            logger.error("Command result loop error: %s", e, exc_info=True)
        await asyncio.sleep(interval)


async def _watchdog_loop(
    shutdown_event: asyncio.Event,
    interval: int = 10,
    _sd_notify: Any = None,  # injected by tests
    client: Optional[httpx.AsyncClient] = None,
    config: Optional[Dict[str, Any]] = None,
    _now: Optional[Callable[[], float]] = None,  # injected by tests
) -> None:
    """Periodically notify systemd that the agent is alive (``WATCHDOG=1``).

    Also monitors background task health: if any task hasn't completed in
    2x its expected interval, emits an audit event to the backend.

    When ``systemd`` is not available or the ``systemd`` Python module is not
    installed this loop still performs task health monitoring.
    """
    sd_notify: Any = _sd_notify
    if sd_notify is None:
        try:
            import systemd.daemon  # type: ignore[import-untyped, import-not-found]

            sd_notify = systemd.daemon.notify
        except ImportError:
            pass

    _reported_stale: set = set()
    # Detect a wall-clock jump across a host sleep/hibernate even when no
    # Electron powerMonitor is attached (macOS pre-login LaunchDaemon or
    # standalone/Linux runs). A normal tick returns after ~interval seconds;
    # a much larger gap means the process was suspended (or the event loop was
    # stalled), so reset stale HTTP connections and wake the runtime loops.
    now_fn = _now or time.time
    last_tick_wall = now_fn()
    sleep_wake_gap_seconds = 5.0

    while not shutdown_event.is_set():
        now_wall = now_fn()
        if (now_wall - last_tick_wall) > (interval + sleep_wake_gap_seconds):
            logger.info(
                "System sleep/resume detected during watchdog wait; waking agent loops"
            )
            try:
                request_push_wake()
            except (
                Exception
            ) as exc:  # noqa: BLE001 - wake failure must not kill watchdog
                logger.warning("Sleep/resume wake signal failed: %s", exc)
        last_tick_wall = now_wall
        try:
            if sd_notify is not None:
                sd_notify("WATCHDOG=1")
        except Exception as exc:
            logger.warning("systemd watchdog notification failed: %s", exc)

        # Dedicated liveness signal for the Android supervisor: it must not
        # depend on backend heartbeat delivery, which can pause for suspension
        # or long configured intervals without the event loop being hung.
        emit_agent_event(
            EVENT_RUNTIME_ALIVE,
            device_id=(config or {}).get("device_id"),
        )

        # Liveness heartbeat for the Electron supervisor: when the app spawns us
        # with HOMEPOT_AGENT_HEARTBEAT set, emit a reserved line each cycle so
        # the supervisor can detect a hung (not exited) agent and restart it.
        if os.environ.get("HOMEPOT_AGENT_HEARTBEAT"):
            print("__HOMEPOT_AGENT_ALIVE__", flush=True)

        # Check task health and emit audit events for stale tasks
        stale = _get_stale_tasks()
        for task_name in stale:
            if task_name not in _reported_stale:
                _reported_stale.add(task_name)
                logger.warning("Watchdog: task '%s' appears stuck", task_name)
                if client is not None and config is not None:
                    try:
                        from homepot.agent.utils.event_reporter import (
                            emit_audit_event,
                        )

                        await emit_audit_event(
                            client,
                            config,
                            event_type="agent_watchdog_stale_task",
                            description=f"Watchdog detected stale task: {task_name}",
                            metadata={"task": task_name},
                        )
                    except Exception:
                        pass
        # Clear reported set for tasks that recovered
        for task_name in list(_reported_stale):
            if task_name not in stale:
                _reported_stale.discard(task_name)

        await _wait_with_shutdown(interval, shutdown_event)


async def _wait_with_shutdown(interval: int, shutdown_event: asyncio.Event) -> None:
    """Sleep for *interval* seconds or until *shutdown_event* is set."""
    try:
        await asyncio.wait_for(shutdown_event.wait(), timeout=interval)
    except asyncio.TimeoutError:
        pass
    except asyncio.CancelledError:
        shutdown_event.set()


async def _force_shutdown_after_timeout(
    shutdown_event: asyncio.Event, timeout: float
) -> None:
    """Force-exit if graceful shutdown does not complete within *timeout*.

    The countdown only starts once ``shutdown_event`` is set (by a signal
    handler or the service wrapper), so the agent runs indefinitely under
    normal operation and this task is a pure backstop for tasks that hang
    during shutdown.
    """
    await shutdown_event.wait()
    await asyncio.sleep(timeout)
    if is_android():
        logger.warning(
            "Shutdown timeout (%ss) reached; Kotlin supervisor owns process "
            "lifecycle on Android",
            timeout,
        )
        return
    logger.warning("Shutdown timeout (%ss) reached, forcing exit", timeout)
    os._exit(1)


def _pop_next_result(app: Any) -> tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Pop the first available command result from IPC storage."""
    with app.state.state_lock:
        keys = list(app.state.command_results.keys())
        if not keys:
            return (None, None)
        cid = keys[0]
        result = app.state.command_results.pop(cid)
    return (cid, result)


def _firmware_version() -> str:
    """Return the host's firmware version.

    On Windows this is the BIOS/UEFI version. Other platforms fall back to the
    OS build/kernel version because a general-purpose OS has no single firmware
    value to report.
    """
    return get_firmware_version()


_DEVICE_DNA_PATH_SUFFIX = "/api/v1/agent/device-dna"


def _is_device_dna_url(url: object) -> bool:
    """Return True when a queued URL targets device-DNA registration."""
    path = str(url).split("?", 1)[0].rstrip("/")
    return path.endswith(_DEVICE_DNA_PATH_SUFFIX)


def _registration_token(value: Any) -> Optional[str]:
    """Normalise an optional push token for retry staleness checks."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _discard_queued_device_dna(retry_queue: RetryQueue) -> None:
    """Drop queued device-DNA retries superseded by a newer registration."""
    items = retry_queue.load()
    kept = [item for item in items if not _is_device_dna_url(item.get("url", ""))]
    if len(kept) != len(items):
        retry_queue.save(kept)


def _device_dna_retry_is_current(item: Dict[str, Any], config: Dict[str, Any]) -> bool:
    """Return True when a queued device-DNA retry matches the active token."""
    payload = item.get("payload")
    item_token = payload.get("device_token") if isinstance(payload, dict) else None
    expected_token = config.get("device_token") or config.get("push_token")
    return _registration_token(item_token) == _registration_token(expected_token)


async def send_registration(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    retry_queue: RetryQueue,
    push_channel_uri: Optional[str] = None,
) -> None:
    """Send initial device registration payload with static device DNA.

    Parameters
    ----------
    push_channel_uri:
        Optional WNS push channel URI to register with the backend.
    """
    try:
        # Payload sent to POST /api/v1/agent/device-dna
        # {
        #   "device_id": "android-pos-001",
        #   "site_id": "site-1234",
        #   "device_name": "Front POS",
        #   "device_type": "pos_terminal",
        #   "mac_address": "00:11:22:33:44:55",
        #   "os_details": "Android 13",
        #   "local_ip": "192.168.1.20",
        #   "wan_ip": "203.0.113.10"
        # }
        payload: Dict[str, Any] = {
            "device_id": config["device_id"],
            "site_id": config["site_id"],
            "device_name": config.get("device_name"),
            "device_type": config.get("device_type", "pos_terminal"),
            "mac_address": get_mac_address(),
            "os_details": config.get("os_details"),
            "firmware_version": _firmware_version(),
            "agent_version": config.get("app_version"),
            "local_ip": get_local_ip(),
            "hostname": socket.gethostname(),
            "device_source": "physical",
            "hardware": {
                "cpu_count": psutil.cpu_count(logical=True) if psutil else None,
                "cpu_physical": psutil.cpu_count(logical=False) if psutil else None,
                "total_memory_gb": (
                    round(psutil.virtual_memory().total / (1024**3), 1)
                    if psutil
                    else None
                ),
                "processor": platform.processor() or None,
                "arch": platform.machine(),
            },
            "wan_ip": get_wan_ip(),
            "peripherals": get_connected_peripherals(),
        }
        if push_channel_uri:
            payload["device_token"] = push_channel_uri
            config["device_token"] = push_channel_uri
        register_url = f"{config['backend_url'].rstrip('/')}/api/v1/agent/device-dna"
        if await post_json(client, register_url, payload, get_auth_headers(config)):
            _discard_queued_device_dna(retry_queue)
        else:
            retry_queue.enqueue({"url": register_url, "payload": payload})
    except DeviceRemovedError as e:
        logger.error("Registration: device removed from backend (%s)", e)
        _request_unpaired_stop()
    except DeviceSuspendedError as e:
        logger.info("Registration skipped: device suspended (%s)", e)
    except PermanentDeliveryError as e:
        logger.error("Registration permanently failed (%s)", e)
    except Exception as e:
        logger.error("Registration payload build/send failed: %s", e, exc_info=True)


async def _push_token_refresh_loop(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    retry_queue: RetryQueue,
    token_event: asyncio.Event,
    registration_lock: asyncio.Lock,
) -> None:
    """Re-register device DNA when the native Android FCM token changes."""
    while True:
        await token_event.wait()
        token_event.clear()
        token = get_android_push_token()
        if not token:
            continue
        logger.info("Push token updated; re-registering device DNA")
        async with registration_lock:
            config["device_token"] = token
            _discard_queued_device_dna(retry_queue)
            await send_registration(client, config, retry_queue, push_channel_uri=token)


async def send_final_offline_heartbeat(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
) -> None:
    """Best-effort final heartbeat marking the device OFFLINE on graceful stop.

    The backend sets the device's status to OFFLINE and clears its heartbeat
    timestamp, so the Dashboard reflects the offline state immediately instead
    of waiting out the online window. A 403 means the device was already
    unpaired (lifecycle/credential revoked) — it is already OFFLINE, so this is
    expected and logged quietly.
    """
    url = f"{config['backend_url'].rstrip('/')}/api/v1/agent/heartbeat"
    try:
        payload = build_heartbeat_payload(
            config["device_id"],
            site_id=config.get("site_id"),
            status="OFFLINE",
            online=False,
        )
        response = await client.post(
            url,
            json=payload,
            headers=get_auth_headers(config),
            timeout=agent_timeout("http_seconds"),
        )
        if response.status_code == 403:
            logger.info("Final offline heartbeat: device already offline (unpaired)")
        elif response.status_code >= 400:
            logger.warning(
                "Final offline heartbeat failed: HTTP %s", response.status_code
            )
        else:
            logger.info("Final offline heartbeat sent")
    except Exception as exc:  # noqa: BLE001 - best-effort shutdown signal
        logger.warning("Final offline heartbeat failed: %s", exc)


async def heartbeat_loop(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    retry_queue: RetryQueue,
    ipc_server: Server | None,
    submission_log: Optional[SubmissionLog] = None,
    wake_event: Optional[asyncio.Event] = None,
) -> None:
    """Continuously send heartbeats and update local IPC state."""
    url = f"{config['backend_url'].rstrip('/')}/api/v1/agent/heartbeat"
    interval = int(config["heartbeat_interval_seconds"])
    was_unreachable = False
    while True:
        try:
            _record_task_activity("heartbeat")
            # Payload sent to POST /api/v1/agent/heartbeat
            # {
            #   "device_id": "android-pos-001",
            #   "site_id": "site-1234",
            #   "status": "ONLINE",
            #   "timestamp": "2026-04-13T12:00:00Z"
            # }
            stale = set(_get_stale_tasks())
            task_health = {
                "heartbeat": "heartbeat" not in stale,
                "telemetry": "telemetry" not in stale,
                "command_poll": "command_poll" not in stale,
            }
            payload = build_heartbeat_payload(
                config["device_id"],
                site_id=config["site_id"],
                status="ONLINE",
                agent_uptime_seconds=int(time.monotonic() - _AGENT_START_TIME),
                agent_restart_count=config.get("agent_restart_count"),
                task_health=task_health,
            )
            ok = await post_json(
                client,
                url,
                payload,
                get_auth_headers(config),
                submission_log=submission_log,
            )
            if ok:
                if ipc_server is not None:
                    update_local_agent_state(
                        ipc_server.config.app,  # type: ignore[arg-type]
                        status="ONLINE",
                        last_heartbeat=payload["timestamp"],
                    )
                emit_agent_event(
                    EVENT_STATUS_CHANGED,
                    status="ONLINE",
                    device_id=config["device_id"],
                    last_heartbeat=payload["timestamp"],
                )
                if was_unreachable:
                    was_unreachable = False
                    try:
                        from homepot.agent.utils.event_reporter import emit_log_event

                        await emit_log_event(
                            client,
                            config,
                            level="info",
                            category="connectivity",
                            message="Backend reachable again: heartbeat succeeded",
                            context={"retry_queue_size": len(retry_queue)},
                        )
                    except Exception:
                        pass
            else:
                was_unreachable = True
                retry_queue.enqueue({"url": url, "payload": payload})
                if ipc_server is not None:
                    update_local_agent_state(
                        ipc_server.config.app,  # type: ignore[arg-type]
                        status="OFFLINE",
                    )
                emit_agent_event(
                    EVENT_STATUS_CHANGED,
                    status="OFFLINE",
                    device_id=config["device_id"],
                    error="heartbeat_failed",
                )
                # Emit connectivity event
                try:
                    from homepot.agent.utils.event_reporter import emit_log_event

                    await emit_log_event(
                        client,
                        config,
                        level="warning",
                        category="connectivity",
                        message="Backend unreachable: heartbeat failed",
                        context={"retry_queue_size": len(retry_queue)},
                    )
                except Exception:
                    pass
        except DeviceSuspendedError as e:
            logger.info("Heartbeat paused: device suspended (%s)", e)
        except (DeviceRemovedError, PermanentDeliveryError) as e:
            if isinstance(e, DeviceRemovedError):
                _request_unpaired_stop()
            logger.error("Heartbeat loop: permanent delivery failure (%s); stopping", e)
            return
        except Exception as e:
            logger.error("Heartbeat loop error: %s", e, exc_info=True)
        if wake_event is not None:
            try:
                await asyncio.wait_for(wake_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass
            wake_event.clear()
        else:
            await asyncio.sleep(interval)


async def telemetry_loop(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    retry_queue: RetryQueue,
    ipc_server: Server | None,
    submission_log: Optional[SubmissionLog] = None,
    agent_state: Optional[Dict[str, Any]] = None,
) -> None:
    """Continuously send telemetry metrics and update local IPC state."""
    url = f"{config['backend_url'].rstrip('/')}/api/v1/agent/telemetry"
    interval = int(config["telemetry_interval_seconds"])
    backend_url = str(config["backend_url"])
    while True:
        try:
            _record_task_activity("telemetry")
            # Payload sent to POST /api/v1/agent/telemetry
            # {
            #   "device_id": "android-pos-001",
            #   "site_id": "site-1234",
            #   "cpu_usage": 20.1,
            #   "memory_usage": 55.4,
            #   "disk_usage": 44.8,
            #   "uptime_seconds": 86400,
            #   "network_latency_ms": 8.4,
            #   "collection_interval_seconds": 30,
            #   "timestamp": "2026-04-13T12:00:30Z"
            # }
            network_latency_ms = await measure_network_latency_ms(client, backend_url)
            payload = build_telemetry_payload(
                config["device_id"],
                network_latency_ms=network_latency_ms,
                collection_interval_seconds=interval,
            )
            payload["site_id"] = config["site_id"]
            # Battery (best-effort; None when no battery present)
            battery = get_battery_snapshot()
            payload["battery_percent"] = battery.get("percent")
            payload["battery_charging"] = battery.get("charging")
            # Battery health (SOH + cycle count; best-effort, OS-specific)
            battery_health = get_battery_health()
            payload["battery_soh_percent"] = battery_health.get("battery_soh_percent")
            payload["battery_cycle_count"] = battery_health.get("battery_cycle_count")
            # Temperature (best-effort; None when sensors are unavailable)
            temp_info = get_device_temperature()
            payload["cpu_temp_c"] = temp_info.get("cpu_temp_c")
            payload["system_temp_c"] = temp_info.get("system_temp_c")
            payload["gpu_temp_c"] = temp_info.get("gpu_temp_c")
            # CPU speed (best-effort; None when unavailable)
            payload["cpu_speed_mhz"] = get_cpu_speed()
            payload["cpu_speed_max_mhz"] = get_cpu_max_speed_mhz()
            # Wi-Fi signal + active connections (best-effort; None when unavailable)
            wifi_signal = get_wifi_signal_info()
            payload["wifi_signal_dbm"] = wifi_signal.get("signal_dbm")
            payload["wifi_link_rate_mbps"] = wifi_signal.get("link_rate_mbps")
            payload["active_connections"] = get_active_connections()
            # Security posture (cached by security_loop; missing means unknown)
            _apply_security_metrics(payload, agent_state)
            pos = collect_pos_signals(config.get("pos_signals_source"))
            if pos is not None:
                payload["pos"] = pos
            if agent_state is not None:
                agent_state["metrics"] = payload
            ok = await post_json(
                client,
                url,
                payload,
                get_auth_headers(config),
                submission_log=submission_log,
            )
            if ok and ipc_server is not None:
                update_local_agent_state(
                    ipc_server.config.app,  # type: ignore[arg-type]
                    last_telemetry=payload,
                )
            # Surface security findings; CPU/memory/disk stay in the graphs.
            if ok:
                try:
                    from homepot.agent.utils.event_reporter import emit_posture_event

                    # Critical security finding: surface active threats once per
                    # detection episode rather than on every telemetry cycle.
                    threats = payload.get("active_threat_count")
                    if isinstance(threats, int) and threats > 0:
                        last_warned = (
                            agent_state.get("security_warned_threats")
                            if agent_state is not None
                            else None
                        )
                        if threats != last_warned:
                            await emit_posture_event(
                                client,
                                config,
                                level="warning",
                                message=f"Active threats detected: {threats}",
                                context={"active_threat_count": threats},
                            )
                            if agent_state is not None:
                                agent_state["security_warned_threats"] = threats
                    elif agent_state is not None:
                        agent_state["security_warned_threats"] = None
                    # Post a posture snapshot once per security_loop cycle so
                    # every interval security check is visible on the Posture tab.
                    if agent_state is not None:
                        security = agent_state.get("security")
                        generation = agent_state.get("security_generation")
                        if (
                            isinstance(security, dict)
                            and generation is not None
                            and generation
                            != agent_state.get("security_logged_generation")
                        ):
                            await emit_posture_event(
                                client,
                                config,
                                level=_security_status_level(security),
                                message=_format_security_status(security),
                                context=dict(security),
                            )
                            agent_state["security_logged_generation"] = generation
                except Exception:
                    pass
            if not ok:
                retry_queue.enqueue({"url": url, "payload": payload})
        except DeviceSuspendedError as e:
            logger.info("Telemetry paused: device suspended (%s)", e)
        except (DeviceRemovedError, PermanentDeliveryError) as e:
            if isinstance(e, DeviceRemovedError):
                _request_unpaired_stop()
            logger.error("Telemetry loop: permanent delivery failure (%s); stopping", e)
            return
        except Exception as e:
            logger.error("Telemetry loop error: %s", e, exc_info=True)
        await asyncio.sleep(interval)


async def security_loop(
    config: Dict[str, Any],
    agent_state: Optional[Dict[str, Any]] = None,
) -> None:
    """Collect security posture periodically and cache it for telemetry.

    Antivirus status, definitions age, and active-threat counts run every
    ``security_interval_seconds`` (default 15 minutes). The firewall, OS
    security-update age, and agent file digest (slow signals) run every
    ``security_slow_every_cycles`` cycles (default 4, so every 60 minutes);
    intermediate cycles keep the cached slow values. The collectors run
    non-elevated in a worker thread so a slow PowerShell, ``system_profiler``,
    hashing pass, or ``systemctl`` call never blocks heartbeat or telemetry
    delivery.
    """
    interval = max(60, int(config.get("security_interval_seconds", 900)))
    slow_every = max(1, int(config.get("security_slow_every_cycles", 4)))
    cycle = 0
    while True:
        try:
            _record_task_activity("security")
            include_slow = cycle % slow_every == 0
            posture = await asyncio.to_thread(
                collect_security_posture, include_slow=include_slow, config=config
            )
            if agent_state is not None:
                cached = agent_state.get("security")
                if isinstance(cached, dict):
                    cached.update(posture)
                    agent_state["security"] = cached
                else:
                    agent_state["security"] = posture
                # Bump a generation counter so the telemetry loop can post one
                # Live Logs summary per security cycle, even when values are
                # unchanged (technicians can see the interval check ran).
                agent_state["security_generation"] = (
                    agent_state.get("security_generation", 0) + 1
                )
            logger.debug("Security posture collected: %s", posture)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - never kill the security loop
            logger.warning("Security check failed: %s", e, exc_info=True)
        cycle += 1
        await asyncio.sleep(interval)


async def alerts_loop(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    agent_state: Dict[str, Any],
    submission_log: Optional[SubmissionLog] = None,
) -> None:
    """Evaluate measured telemetry for alert conditions and report them.

    Reads the latest telemetry snapshot captured by ``telemetry_loop`` and
    publishes through ``agent_state["metrics"]``, so alerting is driven by
    genuinely measured values without adding extra host sampling (which would
    disturb the CPU/disk baseline statistics that other loops rely on).

    Conditions are edge-triggered and deduplicated by ``AlertEvaluator``: a
    condition must persist for two consecutive evaluations before an alert is
    sent, an already-reported condition is not re-reported until its
    measurement drops below the clear threshold (hysteresis), and a condition
    that clears is auto-resolved via ``PUT /api/v1/agent/alerts/{id}/resolve``.
    New alert payloads are pushed to ``POST /api/v1/agent/alert``
    (``AgentAlertRequest``), the same ingestion the emulator uses.
    """
    if not bool(config.get("alerts_enabled", True)):
        return
    interval = int(config.get("alerts_interval_seconds", 30))
    backend = str(config["backend_url"]).rstrip("/")
    alert_url = f"{backend}/api/v1/agent/alert"
    evaluator = AlertEvaluator(thresholds=config.get("alert_thresholds"))
    # condition key -> backend alert row id (for auto-resolve on clear)
    active_alert_ids: Dict[str, int] = {}
    while True:
        try:
            headers = get_auth_headers(config)
            cycle = evaluator.alert_candidates(agent_state.get("metrics", {}))

            for condition in cycle.cleared_conditions:
                alert_id = active_alert_ids.pop(condition, None)
                if alert_id is None:
                    continue
                resolve_url = f"{backend}/api/v1/agent/alerts/{alert_id}/resolve"
                ok = await post_json(
                    client,
                    resolve_url,
                    {},
                    headers,
                    submission_log=submission_log,
                    method="PUT",
                )
                if ok:
                    logger.info(
                        "Auto-resolved alert id=%s condition=%s", alert_id, condition
                    )
                else:
                    logger.warning(
                        "Alert resolve failed id=%s condition=%s", alert_id, condition
                    )

            for condition, payload in cycle.new_alerts:
                payload["device_id"] = config["device_id"]
                payload["timestamp"] = utc_now_iso()
                body = await post_json_parsed(
                    client,
                    alert_url,
                    payload,
                    headers,
                    submission_log=submission_log,
                )
                alert_id = body.get("id") if body is not None else None
                if isinstance(alert_id, int):
                    active_alert_ids[condition] = alert_id
                    logger.info(
                        "Reported alert '%s' (severity=%s, id=%s)",
                        payload["title"],
                        payload["severity"],
                        alert_id,
                    )
                else:
                    logger.warning("Alert report failed: %s", payload["title"])
        except DeviceSuspendedError as e:
            logger.info("Alerts paused: device suspended (%s)", e)
        except (DeviceRemovedError, PermanentDeliveryError) as e:
            if isinstance(e, DeviceRemovedError):
                _request_unpaired_stop()
            logger.error("Alert loop: permanent delivery failure (%s); stopping", e)
            return
        except Exception as e:
            logger.error("Alert loop error: %s", e, exc_info=True)
        await asyncio.sleep(interval)


async def live_logs_loop(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
) -> None:
    """Periodically stream a status snapshot to the Dashboard's Live Logs.

    Unlike the telemetry loop (which posts metrics to ``/api/v1/agent/telemetry``
    for storage/analytics), this loop pushes a compact, human-readable status
    line to ``POST /api/v1/agent/logs`` on a configurable cadence so the
    Dashboard "Live Logs" tab shows near-real-time device activity *without*
    requiring a ``status_request`` command to trigger each update.

    The snapshot is deduplicated: a new line is only posted when the reported
    values changed since the previous iteration, so a healthy idle device does
    not spam the log table with identical lines every interval.
    """
    interval = int(config.get("live_log_interval_seconds", 30))
    last_signature: Optional[str] = None
    while True:
        try:
            report = build_status_report(config)
            signature = json.dumps(
                {
                    "battery_percent": report.get("battery_percent"),
                    "battery_charging": report.get("battery_charging"),
                    "network_connection_type": report.get("network_connection_type"),
                    "network_ssid": report.get("network_ssid"),
                    "network_download_bytes_s": report.get("network_download_bytes_s"),
                    "network_upload_bytes_s": report.get("network_upload_bytes_s"),
                    "wifi_signal_dbm": report.get("wifi_signal_dbm"),
                    "active_connections": report.get("active_connections"),
                    "cpu_temp_c": report.get("cpu_temp_c"),
                    "system_temp_c": report.get("system_temp_c"),
                    "gpu_temp_c": report.get("gpu_temp_c"),
                    "cpu_speed_mhz": report.get("cpu_speed_mhz"),
                },
                sort_keys=True,
            )
            if signature != last_signature:
                await _report_status_to_live_logs(client, config, report)
                last_signature = signature
        except asyncio.CancelledError:
            raise
        except DeviceSuspendedError as e:
            logger.info("Live logs paused: device suspended (%s)", e)
        except (DeviceRemovedError, PermanentDeliveryError) as e:
            if isinstance(e, DeviceRemovedError):
                _request_unpaired_stop()
            logger.error("Live log loop: permanent delivery failure (%s); stopping", e)
            return
        except Exception as e:
            logger.error("Live log loop error: %s", e, exc_info=True)
        await asyncio.sleep(interval)


async def _post_queued_retry(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    item: Dict[str, Any],
    submission_log: Optional[SubmissionLog],
) -> bool:
    """Post one queued payload and return True when accepted."""
    return await post_json(
        client,
        item["url"],
        item["payload"],
        get_auth_headers(config),
        submission_log=submission_log,
        method=str(item.get("method", "POST")),
    )


async def _flush_device_dna_retry(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    retry_queue: RetryQueue,
    item: Dict[str, Any],
    submission_log: Optional[SubmissionLog],
) -> None:
    """Flush a device-DNA retry unless a newer token superseded it."""
    if not _device_dna_retry_is_current(item, config):
        logger.info("Dropping stale queued device-DNA retry")
        return
    if await _post_queued_retry(client, config, item, submission_log):
        _discard_queued_device_dna(retry_queue)
    else:
        retry_queue.requeue(item)


async def _flush_queued_retry(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    retry_queue: RetryQueue,
    item: Dict[str, Any],
    submission_log: Optional[SubmissionLog],
    registration_lock: Optional[asyncio.Lock],
) -> None:
    """Flush one queued item, serializing device-DNA retries with refreshes."""
    if _is_device_dna_url(item.get("url", "")):
        if registration_lock is None:
            await _flush_device_dna_retry(
                client, config, retry_queue, item, submission_log
            )
            return
        async with registration_lock:
            await _flush_device_dna_retry(
                client, config, retry_queue, item, submission_log
            )
        return
    if not await _post_queued_retry(client, config, item, submission_log):
        retry_queue.requeue(item)


async def retry_flush_loop(
    client: httpx.AsyncClient,
    config: Dict[str, Any],
    retry_queue: RetryQueue,
    submission_log: Optional[SubmissionLog] = None,
    *,
    registration_lock: Optional[asyncio.Lock] = None,
    wake_event: Optional[asyncio.Event] = None,
) -> None:
    """Flush queued failed payloads to backend at a fixed interval.

    Uses :meth:`~RetryQueue.dequeue_ready` so that each item respects
    exponential backoff.  Items that still fail are re-enqueued with an
    incremented retry count via :meth:`~RetryQueue.requeue`.  Device-DNA
    retries are serialized with token refreshes and dropped when their token
    is stale.
    """
    interval = int(config["retry_flush_interval_seconds"])
    while True:
        try:
            queued_items = retry_queue.dequeue_ready()
            for item in queued_items:
                try:
                    await _flush_queued_retry(
                        client,
                        config,
                        retry_queue,
                        item,
                        submission_log,
                        registration_lock,
                    )
                except DeviceSuspendedError:
                    # Suspension is temporary; keep the payload queued so it
                    # flushes once the device is resumed.
                    retry_queue.requeue(item)
                except PermanentDeliveryError as e:
                    # 404/409: this payload will never be accepted; drop it and
                    # move on to the next item rather than retrying forever.
                    logger.warning(
                        "Dropping queued item after permanent failure: %s", e
                    )
        except DeviceSuspendedError as e:
            logger.info("Retry flush paused: device suspended (%s)", e)
        except DeviceRemovedError as e:
            logger.error(
                "Retry flush loop: device removed from backend (%s); stopping", e
            )
            _request_unpaired_stop()
            return
        except Exception as e:
            logger.error("Retry flush loop error: %s", e, exc_info=True)
        if wake_event is not None:
            try:
                await asyncio.wait_for(wake_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass
            wake_event.clear()
        else:
            await asyncio.sleep(interval)


def start_local_ipc_server(config: Dict[str, Any]) -> Server | None:
    """Start local IPC server on localhost in a background thread."""
    if is_android() or not _LOCAL_IPC_AVAILABLE:
        return None
    if not bool(config.get("ipc_enabled", True)):
        return None

    # Generate a per-run bearer token unless one is configured so that the
    # localhost IPC endpoints are not reachable by arbitrary local processes.
    token = config.get("ipc_token")
    if not token:
        token = secrets.token_urlsafe(32)

    try:
        app = create_local_ipc_app(
            LocalAgentState(device_id=config["device_id"], status="STARTING"),
            token=token,
        )
        uv_config = Config(
            app=app,
            host=str(config["ipc_host"]),
            port=int(config["ipc_port"]),
            log_level="warning",
        )
        server = Server(uv_config)

        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        logger.info(
            "Local IPC server started on http://%s:%s",
            config["ipc_host"],
            config["ipc_port"],
        )
        return server
    except Exception as e:
        logger.error("Failed to start local IPC server: %s", e, exc_info=True)
        return None


def _build_tls_config(cred: CredentialStorage) -> Dict[str, Any]:
    """Build an httpx-compatible TLS configuration from credential storage.

    Returns a dict with keys ``verify`` and optionally ``cert`` that can be
    unpacked into ``httpx.AsyncClient(...)``.
    """
    tls_kw: Dict[str, Any] = {"verify": cred.get_tls_verify()}

    ca_cert = cred.get_tls_ca_cert()
    if ca_cert:
        ctx = ssl.create_default_context(cafile=ca_cert)
        tls_kw["verify"] = ctx

    client_cert = cred.get_tls_client_cert()
    client_key = cred.get_tls_client_key()
    if client_cert and client_key:
        tls_kw["cert"] = (client_cert, client_key)
    elif client_cert:
        tls_kw["cert"] = client_cert

    return tls_kw


def _build_client_config(cred: CredentialStorage) -> Dict[str, Any]:
    """Build an httpx-compatible client config combining TLS and proxy.

    Returns a dict that can be unpacked into ``httpx.AsyncClient(...)``.
    """
    config: Dict[str, Any] = _build_tls_config(cred)
    proxy_kw = build_httpx_proxy_kwargs()
    config.update(proxy_kw)
    return config


async def bootstrap_agent(
    backend_url: str,
    intent_id: str,
    claim_token: str,
    device_name: Optional[str] = None,
    device_type: str = "pos_terminal",
    os_details: Optional[str] = None,
    expected_device_identity: Optional[str] = None,
) -> Dict[str, Any]:
    """Provision this device by claiming an enrolment intent.

    Steps
    -----
    1. Ensure a persistent device identity exists.
    2. Call ``POST /api/v1/enrolment-intents/{intent_id}/claim``.
    3. Persist the returned credentials in ``CredentialStorage``.
    4. Register device DNA via ``POST /api/v1/agent/device-dna``.
    5. Return the effective agent configuration.

    Parameters
    ----------
    backend_url:
        Root URL of the Homepot backend (e.g. ``https://api.example.com``).
    intent_id:
        The public ``intent_id`` of a pre-approved enrolment intent.
    claim_token:
        The one-time claim token created with the intent.
    device_name:
        Optional human-friendly display name for this device.
    device_type:
        Device type identifier (default ``"pos_terminal"``).
    os_details:
        Optional OS version string reported by the device.
    expected_device_identity:
        Optional stable hardware identifier for extra validation.
    """
    from homepot.agent.identity import get_or_create_device_id

    device_identity = get_or_create_device_id()
    logger.info("Bootstrapping with device identity: %s", device_identity)

    if not os_details:
        os_details = detect_os_details()
        logger.info("Auto-detected OS details: %s", os_details)
    elif is_android() and not looks_like_android(os_details):
        detected = detect_os_details()
        logger.info(
            "Overriding non-Android OS details %r with %r on Android",
            os_details,
            detected,
        )
        os_details = detected

    cred = create_credential_storage()

    claim_payload: Dict[str, Any] = {
        "claim_token": claim_token,
        "device_name": device_name or device_identity,
        "device_type": device_type,
        "os_details": os_details,
    }
    if expected_device_identity:
        claim_payload["expected_device_identity"] = expected_device_identity

    claim_url = f"{backend_url.rstrip('/')}/api/v1/enrolment-intents/{intent_id}/claim"

    async with httpx.AsyncClient(**build_httpx_proxy_kwargs()) as client:
        response = await client.post(
            claim_url, json=claim_payload, timeout=agent_timeout("http_long_seconds")
        )
        response.raise_for_status()
        result = response.json()

        device_id: str = result["device_id"]
        api_key: str = result["api_key"]
        site_id: str = result["site_id"]

    cred.save(
        {
            "device_id": device_id,
            "api_key": api_key,
            "backend_url": backend_url,
            "site_id": site_id,
            "device_name": device_name or "",
            "device_type": device_type,
            "os_details": os_details or "",
        }
    )

    logger.info("Device provisioned: %s (site: %s)", device_id, site_id)

    config = load_agent_config()
    client_kw = _build_client_config(cred)

    try:
        async with httpx.AsyncClient(**client_kw) as client:
            wns_channel: Optional[str] = None
            if sys.platform == "win32":
                from homepot.agent.utils.wns_push import WNSPushChannelManager

                wns_mgr = WNSPushChannelManager(cred)
                wns_channel = wns_mgr.get_or_create_channel()

            payload: Dict[str, Any] = {
                "device_id": config["device_id"],
                "site_id": str(config.get("site_id") or ""),
                "device_name": config.get("device_name"),
                "device_type": config.get("device_type", "pos_terminal"),
                "mac_address": get_mac_address(),
                "os_details": config.get("os_details"),
                "firmware_version": _firmware_version(),
                "agent_version": config.get("app_version"),
                "local_ip": get_local_ip(),
                "wan_ip": get_wan_ip(),
                "peripherals": get_connected_peripherals(),
            }
            if wns_channel:
                payload["device_token"] = wns_channel
            elif config.get("device_token"):
                payload["device_token"] = config["device_token"]
            dna_url = f"{config['backend_url'].rstrip('/')}/api/v1/agent/device-dna"
            dna_resp = await client.post(
                dna_url,
                json=payload,
                headers=get_auth_headers(config),
                timeout=agent_timeout("http_long_seconds"),
            )
            dna_resp.raise_for_status()
            logger.info("Device DNA registered: %s", device_id)
    except Exception as e:
        logger.warning("Device DNA registration failed during bootstrap: %s", e)

    return config


async def run_agent(
    shutdown_event: Optional[asyncio.Event] = None,
) -> AgentLifecycleResult:
    """Run agent runtime tasks: registration, heartbeat, telemetry, job reporting, and retry.

    Parameters
    ----------
    shutdown_event:
        Optional external event that triggers graceful shutdown.  When not
        provided, the agent creates its own and wires it to SIGTERM/SIGINT.
        Used by the Windows service wrapper to translate SvcStop into
        an asyncio shutdown.

    Returns
    -------
    AgentLifecycleResult
        On Android the runtime returns a typed result instead of calling
        ``sys.exit`` with desktop process codes. On desktop, restart/unpaired
        still exit with the reserved codes so the Electron supervisor reacts
        as before; a normal stop returns ``stopped``.
    """
    config = load_agent_config()
    emit_agent_event(
        EVENT_STATUS_CHANGED,
        status="starting",
        device_id=config.get("device_id"),
    )

    # Detect unclean shutdown from a previous session: if the clean-shutdown
    # marker is absent the previous process did not exit gracefully (e.g.
    # power loss, crash, kill). A fresh install or post-cleanup first start has
    # neither the marker nor the restart counter; do not flag it as a crash.
    _clean_shutdown_marker = _clean_shutdown_marker_path(config)
    previous_runtime_error_raw = config.get("last_restart_reason")
    previous_runtime_error: Optional[str] = None
    if previous_runtime_error_raw:
        cleaned_reason = str(previous_runtime_error_raw).strip()
        if cleaned_reason:
            previous_runtime_error = cleaned_reason[:300]
    marker_present = os.path.exists(_clean_shutdown_marker)
    try:
        has_prior_restart_count = _restart_count_file().exists()
    except Exception:  # noqa: BLE001 - fail safe: keep crash detection enabled
        has_prior_restart_count = True
    first_session = (
        not marker_present
        and not has_prior_restart_count
        and previous_runtime_error is None
    )
    unclean_previous = not marker_present and not first_session
    if marker_present:
        try:
            os.remove(_clean_shutdown_marker)
        except OSError:
            pass
    if unclean_previous:
        logger.warning(
            "Previous session ended unexpectedly (unclean shutdown detected). "
            "This may indicate a power loss, crash, or forced termination."
        )

    # Track agent restarts for health monitoring
    restart_count = _increment_restart_count()
    config["agent_restart_count"] = restart_count

    # Configure logging with optional file rotation
    log_kwargs = logging_config_from_config(config)
    configure_agent_logging(**log_kwargs)

    cred = create_credential_storage()
    retry_queue = RetryQueue(
        max_entries=int(config.get("retry_queue_max_entries", 500)),
        ttl_seconds=int(config.get("retry_queue_ttl_seconds", 7 * 24 * 60 * 60)),
    )
    command_journal = CommandJournal(
        max_entries=int(config.get("command_journal_max_entries", 500)),
        ttl_seconds=int(config.get("command_journal_ttl_seconds", 86400)),
    )
    submission_log = SubmissionLog(
        Path(config["submission_log_path"])
        if config.get("submission_log_path")
        else None
    )
    ipc_server = start_local_ipc_server(config)
    client_kw = _build_client_config(cred)
    resettable_client = ResettableAsyncClient(client_kw)

    push_listener = create_push_listener(config, cred=cred)
    set_wake_callback = getattr(push_listener, "set_wake_callback", None)
    if callable(set_wake_callback):
        set_wake_callback(resettable_client.reset_connections)
    await push_listener.start()
    heartbeat_wake_event = getattr(push_listener, "heartbeat_wake_event", None)

    push_channel_uri: Optional[str] = None
    if push_listener.wns_channel_mgr is not None:
        push_channel_uri = push_listener.wns_channel_mgr.get_stored_uri()
    if is_android() and not push_channel_uri:
        native_token = config.get("device_token") or config.get("push_token")
        if native_token:
            push_channel_uri = str(native_token)
        else:
            emit_agent_event(
                EVENT_TOKEN_REFRESH_NEEDED,
                reason="device_token_missing",
                device_id=config.get("device_id"),
            )

    shutdown_timeout = int(config.get("shutdown_timeout_seconds", 30))

    if shutdown_event is None:
        shutdown_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        def _handle_signal() -> None:
            """Set the shutdown event and log the signal."""
            logger.info("Shutdown signal received, stopping agent…")
            shutdown_event.set()

        if not is_android():
            try:
                loop.add_signal_handler(signal.SIGTERM, _handle_signal)
                loop.add_signal_handler(signal.SIGINT, _handle_signal)
            except (NotImplementedError, RuntimeError, ValueError):
                logger.warning("Signal handlers not supported on this platform")
            if install_wake_signal_handler(loop):
                logger.info("Wake signal handler installed (SIGUSR1)")
    else:
        loop = asyncio.get_running_loop()

    push_token_listener: Optional[Any] = None
    push_token_event: Optional[asyncio.Event] = None
    if is_android():
        event = asyncio.Event()
        push_token_event = event

        def _handle_push_token_update(_token: str) -> None:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass

        push_token_listener = _handle_push_token_update
        register_push_token_listener(push_token_listener)

    runtime_start_payload: Dict[str, Any] = {
        "state": "running",
        "device_id": config.get("device_id"),
        "os_details": config.get("os_details"),
        "restart_count": restart_count,
        "unclean_shutdown": unclean_previous,
    }
    if previous_runtime_error:
        runtime_start_payload["last_restart_reason"] = previous_runtime_error
    emit_agent_event(EVENT_LIFECYCLE_CHANGED, **runtime_start_payload)

    # Force-exit backstop: waits for the shutdown event before starting its
    # countdown, so it never fires during normal operation.
    force_exit_task = asyncio.ensure_future(
        _force_shutdown_after_timeout(shutdown_event, shutdown_timeout)
    )

    async def _cancel_on_shutdown(tasks: list) -> None:
        """Cancel all agent tasks when shutdown_event is set."""
        await shutdown_event.wait()
        for t in tasks:
            t.cancel()

    device_registration_lock = asyncio.Lock()
    async with resettable_client as client_obj:
        client = cast(httpx.AsyncClient, client_obj)
        async with device_registration_lock:
            await send_registration(
                client, config, retry_queue, push_channel_uri=push_channel_uri
            )

        # Emit agent lifecycle audit event
        from homepot.agent.utils.event_reporter import (
            emit_audit_event,
            emit_log_event,
        )

        start_metadata: Dict[str, Any] = {
            "agent_version": config.get("app_version"),
            "os_details": config.get("os_details"),
            "restart_count": restart_count,
            "unclean_shutdown": unclean_previous,
        }
        if previous_runtime_error:
            start_metadata["last_restart_reason"] = previous_runtime_error
        await emit_audit_event(
            client,
            config,
            event_type="agent_started",
            description=f"Agent started (version {config.get('app_version', 'unknown')})",
            metadata=start_metadata,
        )
        if unclean_previous or previous_runtime_error:
            if unclean_previous:
                restart_detail = (
                    previous_runtime_error or "previous session did not exit cleanly"
                )
                restart_message = (
                    "Agent restarted after unexpected exit: " + restart_detail
                )
                restart_level = "warning"
            else:
                restart_message = "Agent restarted: " + str(previous_runtime_error)
                restart_level = "info"
            restart_context: Dict[str, Any] = {
                "restart_count": restart_count,
                "unclean_shutdown": unclean_previous,
            }
            if previous_runtime_error:
                restart_context["last_restart_reason"] = previous_runtime_error
            await emit_log_event(
                client,
                config,
                level=restart_level,
                category="lifecycle",
                message=restart_message,
                context=restart_context,
            )

        # Shared runtime state: telemetry_loop drops its latest snapshot here
        # so alerts_loop can evaluate genuine values without sampling the host
        # itself.
        agent_state: Dict[str, Any] = {"metrics": {}}

        tasks = [
            asyncio.ensure_future(
                heartbeat_loop(
                    client,
                    config,
                    retry_queue,
                    ipc_server,
                    submission_log,
                    wake_event=heartbeat_wake_event,
                )
            ),
            asyncio.ensure_future(
                telemetry_loop(
                    client,
                    config,
                    retry_queue,
                    ipc_server,
                    submission_log,
                    agent_state,
                )
            ),
            asyncio.ensure_future(live_logs_loop(client, config)),
            asyncio.ensure_future(
                retry_flush_loop(
                    client,
                    config,
                    retry_queue,
                    submission_log,
                    registration_lock=device_registration_lock,
                    wake_event=(
                        heartbeat_wake_event
                        if heartbeat_wake_event is not None
                        else getattr(push_listener, "wake_event", None)
                    ),
                )
            ),
            asyncio.ensure_future(
                alerts_loop(client, config, agent_state, submission_log)
            ),
            asyncio.ensure_future(
                pending_commands_loop(
                    client,
                    config,
                    retry_queue,
                    ipc_server,
                    push_listener.wake_event,
                    shutdown_event,
                    command_journal=command_journal,
                )
            ),
            asyncio.ensure_future(
                command_result_loop(
                    client,
                    config,
                    retry_queue,
                    ipc_server,
                    command_journal=command_journal,
                )
            ),
            asyncio.ensure_future(
                _watchdog_loop(
                    shutdown_event,
                    int(config.get("watchdog_interval_seconds", 10)),
                    client=client,
                    config=config,
                )
            ),
        ]
        if bool(config.get("security_checks_enabled", True)):
            tasks.append(asyncio.ensure_future(security_loop(config, agent_state)))
        if push_token_event is not None:
            tasks.append(
                asyncio.ensure_future(
                    _push_token_refresh_loop(
                        client,
                        config,
                        retry_queue,
                        push_token_event,
                        device_registration_lock,
                    )
                )
            )
        asyncio.ensure_future(_cancel_on_shutdown(tasks))

        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            logger.info("Agent tasks cancelled, shutting down…")
        except Exception as e:
            logger.error("Agent runtime error: %s", e, exc_info=True)

        # Emit agent lifecycle audit event
        try:
            from homepot.agent.utils.event_reporter import emit_audit_event

            await emit_audit_event(
                client,
                config,
                event_type="agent_stopped",
                description="Agent stopped gracefully",
                metadata={"reason": "shutdown_signal"},
            )
        except Exception:
            pass

        # Graceful shutdown: mark the device OFFLINE on the backend now.
        await send_final_offline_heartbeat(client, config)

    # Write clean-shutdown marker so the next startup can detect whether
    # this session ended gracefully.
    try:
        marker_dir = os.path.dirname(_clean_shutdown_marker)
        os.makedirs(marker_dir, exist_ok=True)
        with open(_clean_shutdown_marker, "w") as fh:
            fh.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    except OSError as exc:
        logger.warning("Failed to write clean-shutdown marker: %s", exc)

    logger.info("Agent stopped")

    # Cancel the force-exit backstop now that shutdown has completed.
    force_exit_task.cancel()

    # Cleanup
    set_wake_callback = getattr(push_listener, "set_wake_callback", None)
    if callable(set_wake_callback):
        set_wake_callback(None)
    await push_listener.stop()
    if push_token_listener is not None:
        unregister_push_token_listener(push_token_listener)
    if ipc_server is not None:
        ipc_server.should_exit = True

    # A `restart_agent` command ends with a reserved exit code on desktop so
    # the Electron supervisor respawns without counting it as a crash; Android
    # returns a typed lifecycle result for the Kotlin supervisor instead.
    lifecycle_result = _resolve_lifecycle_result()
    if is_android():
        emit_agent_event(
            EVENT_LIFECYCLE_CHANGED,
            result=lifecycle_result.value,
            device_id=config.get("device_id"),
        )
        logger.info("Android agent runtime stopped: %s", lifecycle_result.value)
        return lifecycle_result

    if lifecycle_result is AgentLifecycleResult.RESTART_REQUESTED:
        logger.info("Exiting with agent-restart code %d", RESTART_AGENT_EXIT_CODE)
        sys.exit(RESTART_AGENT_EXIT_CODE)

    # A device that was unpaired remotely exits with a reserved code so the
    # Electron supervisor stops the agent without counting it as a crash and
    # runs the same cleanup as a local unpair. Print a marker too so the
    # supervisor can react early (before the process exit lands).
    if lifecycle_result is AgentLifecycleResult.UNPAIRED:
        print(UNPAIRED_MARKER, flush=True)
        logger.info("Exiting with unpaired code %d", UNPAIRED_EXIT_CODE)
        sys.exit(UNPAIRED_EXIT_CODE)

    return lifecycle_result


if __name__ == "__main__":
    if "--service-supervisor" in sys.argv[1:]:
        from homepot.agent.utils.service_supervisor import run_service_supervisor

        sys.exit(run_service_supervisor())
    asyncio.run(run_agent())
