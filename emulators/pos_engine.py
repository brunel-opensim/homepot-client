#!/usr/bin/env python3
"""Shared POS device emulator engine.

Simulates a POS terminal device for end-to-end testing of the Dashboard,
User App, and device lifecycle flows without physical hardware.

The engine is OS-agnostic: the operating system only influences the device's
identity (``os_details``, mock MAC/hostname) and the permission capability map
derived from the OS string (see :func:`derive_os_capabilities`). Thin per-OS
wrappers (``linux_pos_emulator.py``, ``android_pos_emulator.py``) supply their
own identity defaults and re-export this engine.

Usage
-----
    python emulators/pos_engine.py --site-id site-it-demo1 --bootstrap-key abc123
    python emulators/pos_engine.py --config my-device.json

The emulator provisions itself via ``POST /devices/bootstrap-provision``,
then runs four concurrent loops:

- **Heartbeat** — ``POST /agent/heartbeat`` at a configurable interval
- **Telemetry** — ``POST /agent/telemetry`` with simulated CPU/memory/disk
  metrics, network latency, plus runtime uptime (``uptime_seconds``)
- **Command polling** — ``GET /devices/pending``, ACK, and respond with mock results;
  a ``status_request`` command returns a live device-status snapshot and posts it
  to the Dashboard's Live Logs tab; composed push commands (``update_config``,
  ``restart``, ``health_check``, or custom actions) are applied/acknowledged,
  summarised to Live Logs, and recorded in the Push History page
- **Live logs** — ``POST /agent/logs`` with realistic POS terminal log lines
- **Audit events** — ``POST /agent/audit`` with realistic device audit events
- **Job history** — ``POST /agent/jobs`` + status updates, so the Dashboard's
  Job History tab shows live queued → completed/failed transitions
- **Alert injection** — ``POST /agent/alert`` with occasional network-latency
  spikes, so the Dashboard's Alerts tab is populated
- **Device permissions** — the emulator grants/revokes device permissions
  (``PATCH`` to the permissions endpoint) to model a device owner's consent, and
  it responds to operator-initiated ``request_permission`` push commands with a
  simulated consent decision (grant or deny) recorded to Live Logs and the
  Audit Trail. Behaviour is driven by ``--permission-consent-mode``.

Credentials are persisted to ``~/.homepot/emulators/<device_name>.json``
so the emulator survives restarts without re-provisioning.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import importlib
import json
import os
from pathlib import Path
import random
import shlex
import signal
import sys
import time
from typing import Any, cast

import httpx

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_BACKEND_URL = "http://localhost:8000"
CREDENTIALS_DIR = Path.home() / ".homepot" / "emulators"

API_BASE_PATH = "/api/v1"
MAX_COMMAND_OUTPUT = 64 * 1024
MOCK_APP_VERSION = "0.3.66"

# Friendly descriptions for command types that do not map to a single OS argv.
# Mirrors ``_DESCRIPTIVE_COMMANDS`` in the backend command poller so emulated
# push history and command results show the same audit text.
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

# ---------------------------------------------------------------------------
# Device permissions
# ---------------------------------------------------------------------------

# Canonical OS-capability logic. Imported from the backend editable install;
# the frozen emulator bundles a copy (emulator.spec datas) that resolves as the
# top-level ``os_capabilities`` module when the backend is not on sys.path.

try:
    _os_capabilities = importlib.import_module("homepot.app.schemas.os_capabilities")
except ModuleNotFoundError:  # frozen emulator: canonical module bundled via spec
    _os_capabilities = importlib.import_module("os_capabilities")

try:
    _command_support = importlib.import_module("homepot.agent.utils.command_support")
except ModuleNotFoundError:  # frozen emulator: canonical module bundled via spec
    _command_support = importlib.import_module("command_support")

ALL_PERMISSION_KEYS = _os_capabilities.ALL_PERMISSION_KEYS
derive_os_capabilities = _os_capabilities.derive_capabilities
derive_push_channel = _os_capabilities.derive_push_channel
command_os_support_error = _command_support.command_os_support_error
required_permissions_for_command = _command_support.required_permissions_for_command

PERMISSION_CONSENT_MODES = ("auto", "fixed", "deny", "external")


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass
class EmulatorConfig:
    backend_url: str = DEFAULT_BACKEND_URL
    site_id: str = ""
    bootstrap_key: str = ""
    device_name: str = "linux-pos-emulator-1"
    device_type: str = "pos_terminal"
    os_details: str = "Linux 6.8.0 (Debian 12)"
    mock_mac: str = "02:42:ac:11:00:02"
    mock_ip: str = "192.168.1.100"
    mock_hostname: str = "linux-pos-001"
    mock_firmware: str = "2.4.1"
    heartbeat_interval: float = 10.0
    telemetry_interval: float = 15.0
    command_poll_interval: float = 15.0
    push_poll_interval: float = 15.0
    logs_interval: float = 15.0
    audit_interval: float = 60.0
    jobs_interval: float = 30.0
    alerts_interval: float = 90.0
    command_failure_rate: float = 0.1
    permission_consent_mode: str = "auto"
    permission_sync_interval: float = 20.0

    @classmethod
    def from_dict(cls, d: dict) -> EmulatorConfig:
        return cls(
            backend_url=d.get("backend_url", DEFAULT_BACKEND_URL),
            site_id=d.get("site_id", ""),
            bootstrap_key=d.get("bootstrap_key", ""),
            device_name=d.get("device_name", "linux-pos-emulator-1").strip(),
            device_type=d.get("device_type", "pos_terminal"),
            os_details=d.get("os_details", "Linux 6.8.0 (Debian 12)"),
            mock_mac=d.get("mock_mac", "02:42:ac:11:00:02"),
            mock_ip=d.get("mock_ip", "192.168.1.100"),
            mock_hostname=d.get("mock_hostname", "linux-pos-001"),
            mock_firmware=d.get("mock_firmware", "2.4.1"),
            heartbeat_interval=float(d.get("heartbeat_interval_seconds", 10)),
            telemetry_interval=float(d.get("telemetry_interval_seconds", 15)),
            command_poll_interval=float(d.get("command_poll_interval_seconds", 15)),
            push_poll_interval=float(d.get("push_poll_interval_seconds", 15)),
            logs_interval=float(d.get("logs_interval_seconds", 15)),
            audit_interval=float(d.get("audit_interval_seconds", 60)),
            jobs_interval=float(d.get("jobs_interval_seconds", 30)),
            alerts_interval=float(d.get("alerts_interval_seconds", 90)),
            command_failure_rate=float(d.get("command_failure_rate", 0.1)),
            permission_consent_mode=d.get("permission_consent_mode", "auto"),
            permission_sync_interval=float(
                d.get("permission_sync_interval_seconds", 20)
            ),
        )

    def to_credentials(self, device_id: str, api_key: str) -> dict:
        return {
            "device_id": device_id,
            "api_key": api_key,
            "site_id": self.site_id,
            "device_name": self.device_name,
            "device_type": self.device_type,
            "os_details": self.os_details,
            "mock_mac": self.mock_mac,
            "mock_ip": self.mock_ip,
            "mock_hostname": self.mock_hostname,
            "mock_firmware": self.mock_firmware,
        }


# ---------------------------------------------------------------------------
# Simulated metrics
# ---------------------------------------------------------------------------


class SimulatedMetrics:
    """Generates realistic-looking system metrics that vary over time."""

    def __init__(self) -> None:
        self._cpu_baseline = random.uniform(15, 35)
        self._mem_baseline = random.uniform(40, 55)
        self._disk_baseline = random.uniform(30, 45)
        self._latency_baseline = random.uniform(3, 12)
        self._tick = 0

    def sample(self) -> dict[str, float]:
        self._tick += 1

        cpu = self._cpu_baseline + random.gauss(0, 8)
        if self._tick % random.randint(15, 30) == 0:
            cpu += random.uniform(30, 55)
        cpu = max(0, min(100, cpu))

        mem = self._mem_baseline + random.gauss(0, 3)
        mem = max(0, min(100, mem))

        disk = self._disk_baseline + random.gauss(0, 1.5)
        disk = max(0, min(100, disk))

        latency = self._latency_baseline + random.gauss(0, 2.5)
        if self._tick % random.randint(30, 60) == 0:
            latency += random.uniform(20, 80)
        latency = max(1, latency)

        return {
            "cpu_usage": round(cpu, 1),
            "memory_usage": round(mem, 1),
            "disk_usage": round(disk, 1),
            "network_latency_ms": round(latency, 1),
        }


# ---------------------------------------------------------------------------
# Credential persistence
# ---------------------------------------------------------------------------


def _credentials_path(name: str) -> Path:
    return CREDENTIALS_DIR / f"{name}.json"


def load_credentials(device_name: str) -> dict | None:
    path = _credentials_path(device_name)
    if path.exists():
        try:
            return cast(dict, json.loads(path.read_text()))
        except (json.JSONDecodeError, OSError):
            return None
    return None


def save_credentials(device_name: str, data: dict) -> None:
    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    path = _credentials_path(device_name)
    path.write_text(json.dumps(data, indent=2))
    path.chmod(0o600)


# ---------------------------------------------------------------------------
# Emulator
# ---------------------------------------------------------------------------


class POSEmulator:
    """Runs a simulated POS device lifecycle against the backend."""

    def __init__(
        self,
        config: EmulatorConfig,
        banner: str = "HOMEPOT POS Emulator",
    ) -> None:
        self.config = config
        self._banner = banner
        self._device_id: str | None = None
        self._api_key: str | None = None
        self._shutdown_event = asyncio.Event()
        self._command_wake_event = asyncio.Event()
        self._metrics = SimulatedMetrics()
        self._started = time.monotonic()
        self._boot_time = datetime.now(timezone.utc).isoformat()
        self._config_version: str = "1.0.1"
        self._applied_config: dict[str, object] = {}
        self._capabilities: dict[str, bool] = derive_os_capabilities(config.os_details)
        self._push_channel: str | None = derive_push_channel(config.os_details)
        self._family: str | None = _os_capabilities.os_family(config.os_details)
        self._push_token: str | None = (
            self._new_push_token() if self._push_channel else None
        )
        self._granted: dict[str, bool] = {k: False for k in ALL_PERMISSION_KEYS}
        self._suspension_notified = False
        self._http: httpx.AsyncClient

    @property
    def device_id(self) -> str:
        assert self._device_id is not None
        return self._device_id

    @property
    def api_key(self) -> str:
        assert self._api_key is not None
        return self._api_key

    @property
    def _backend(self) -> str:
        return self.config.backend_url.rstrip("/") + API_BASE_PATH

    def _headers(self) -> dict[str, str]:
        return {"X-Device-ID": self.device_id, "X-API-Key": self.api_key}

    def _suspension_silencer(self, status_code: int) -> bool:
        """Suppress repeated 403 chatter while the device is suspended.

        A suspension is enforced server-side, so every emulated loop keeps
        getting 403s until the device is resumed or unpaired. Instead of
        flooding the console on every tick, announce the condition once and
        then stay silent until a non-403 response arrives (the device was
        resumed), so a later suspension is announced again.

        Returns ``True`` when the caller should skip its own error print.
        """
        if status_code != 403:
            self._suspension_notified = False
            return False
        if not self._suspension_notified:
            print(
                "  [device] suspended or unpaired - telemetry and commands are"
                " blocked; will resume automatically when re-activated"
            )
            self._suspension_notified = True
        return True

    # --
    # OS-specific behavior hooks
    # --

    @property
    def push_channel(self) -> str | None:
        """Name of the push transport this OS uses (``fcm``/``wns``/``apns``)."""
        return self._push_channel

    @property
    def push_token(self) -> str | None:
        """Synthetic push registration token (only for push-capable OSes)."""
        return self._push_token

    def _new_push_token(self) -> str:
        """Generate a fake push registration token for the used channel."""
        channel = self._push_channel or "push"
        prefix = {
            "fcm": "fcm:emulator",
            "wns": "https://wns.notify.windows.com/?token=emulator",
            "apns": "apns://emulator",
        }.get(channel, "push:emulator")
        suffix = hex(random.getrandbits(64))[2:]
        return f"{prefix}:{suffix}"

    def _push_delivery_note(self, command_type: str) -> str | None:
        """OS-specific push behavior: how a command was delivered.

        Returns a short human-readable delivery note, or ``None`` when the
        device has no push channel (plain HTTP polling).
        """
        if not self._push_channel:
            return None
        channel = {
            "fcm": "pushed via FCM",
            "wns": "pushed via WNS",
            "apns": "pushed via APNs",
        }.get(self._push_channel, "pushed")
        return f"{command_type} {channel}"

    # --
    # Device permissions
    # --

    def _default_permission_grants(self) -> dict[str, bool]:
        """Consent granted at boot for the current mode and OS."""
        if self.config.permission_consent_mode == "deny":
            return {k: False for k in ALL_PERMISSION_KEYS}
        # ``auto`` and ``fixed`` start by granting every supported permission.
        return {k: bool(self._capabilities.get(k, False)) for k in ALL_PERMISSION_KEYS}

    async def _refresh_device_permissions(self) -> bool:
        try:
            resp = await self._http.get(
                f"{self._backend}/devices/device/{self.device_id}/permissions",
                headers=self._headers(),
            )
            if resp.status_code >= 400:
                print(f"  [permissions] refresh error: {resp.status_code}")
                return False
            data = resp.json().get("data", {})
            permissions = data.get("permissions", {})
            if not isinstance(permissions, dict):
                return False
            self._granted = {
                key: bool(permissions.get(key, False)) for key in ALL_PERMISSION_KEYS
            }
            return True
        except httpx.RequestError as exc:
            print(f"  [permissions] refresh connection error: {exc}")
            return False

    def _permission_denial(self, command_type: str, payload: object) -> str | None:
        """Enforce canonical OS support and permission requirements.

        Uses the same ``command_support`` matrix as the backend and real agent:
        unsupported command/OS pairs fail closed with an explicit error, and
        permission overrides (Android Manage-tier commands) stay in sync.
        """
        family = _os_capabilities.os_family(self.config.os_details)
        os_error: str | None = command_os_support_error(command_type, family)
        if os_error:
            return os_error
        data = self._payload_data(payload)
        required: list[str] = required_permissions_for_command(
            command_type,
            data,
            os_family=family,
            is_android_device=family == "android",
        )
        missing = [key for key in required if not self._granted.get(key, False)]
        if missing:
            return (
                f"Permission denied: {', '.join(missing)} "
                f"not granted for '{command_type}'"
            )
        return None

    @staticmethod
    def _payload_data(payload: object) -> dict[str, Any]:
        """Extract command data like the real agent's ``_command_data``."""
        if not isinstance(payload, dict):
            return {}
        data = payload.get("data")
        return data if isinstance(data, dict) else payload

    def _consent_for_request(self) -> bool:
        """Whether the simulated owner consents to an operator permission request."""
        if self.config.permission_consent_mode == "deny":
            return False
        if self.config.permission_consent_mode == "fixed":
            return True
        # ``auto``: mostly consent, occasionally deny to exercise the prompt path.
        return random.random() < 0.8

    async def _update_device_permissions(self, changes: dict[str, bool]) -> None:
        """PATCH the device's permission grants to the backend (device-cred auth)."""
        try:
            resp = await self._http.patch(
                f"{self._backend}/devices/device/{self.device_id}/permissions",
                json={"permissions": changes},
                headers=self._headers(),
            )
            if resp.status_code >= 400:
                print(
                    f"  [permissions] update error: {resp.status_code} {resp.text[:120]}"
                )
            else:
                print(f"  [permissions] synced: {changes}")
        except httpx.RequestError as exc:
            print(f"  [permissions] update connection error: {exc}")

    async def _report_permission_audit(
        self, permission: str, granted: bool, actor: str, action: str
    ) -> None:
        """Post a permission-related event to the Dashboard Audit Trail."""
        verb = "granted" if granted else "denied"
        description = f"Permission '{permission}' {verb} ({action}) by {actor}"
        try:
            resp = await self._http.post(
                f"{self._backend}/agent/audit",
                json={
                    "device_id": self.device_id,
                    "event_type": "permission_change",
                    "description": description,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                },
                headers=self._headers(),
            )
            if resp.status_code >= 400:
                print(
                    f"  [permissions] audit error: {resp.status_code} {resp.text[:120]}"
                )
            else:
                print(f"  [permissions] {description}")
        except httpx.RequestError as exc:
            print(f"  [permissions] audit connection error: {exc}")

    async def _apply_permission_result(
        self, result: dict, payload: dict | None
    ) -> None:
        """Persist an operator-initiated permission request outcome on the device."""
        res = result.get("result")
        if not isinstance(res, dict):
            return
        permission = res.get("permission")
        if not permission or permission not in ALL_PERMISSION_KEYS:
            return
        action = res.get("action", "grant")
        granted = bool(res.get("granted"))
        data = payload.get("data") if payload else None
        data = data if isinstance(data, dict) else {}
        requested_by = data.get("requested_by") or "HOMEPOT operator"

        self._granted[permission] = granted
        await self._update_device_permissions({permission: granted})
        await self._report_permission_audit(permission, granted, requested_by, action)

    async def _apply_default_consent(self) -> None:
        if self.config.permission_consent_mode == "external":
            await self._refresh_device_permissions()
            print("  [permissions] consent managed by User App")
            return
        self._granted = self._default_permission_grants()
        await self._update_device_permissions(dict(self._granted))
        print(
            "  [permissions] consent: "
            + " ".join(f"{k}={v}" for k, v in self._granted.items())
        )

    async def _consent_loop(self) -> None:
        """Device-initiated consent: the device owner toggles grants over time."""
        while not self._shutdown_event.is_set():
            try:
                if self.config.permission_consent_mode == "auto":
                    supported = [
                        k for k in ALL_PERMISSION_KEYS if self._capabilities.get(k)
                    ]
                    if supported and random.random() < 0.6:
                        key = random.choice(supported)
                        grant = random.random() < 0.6
                        if self._granted.get(key, False) != grant:
                            self._granted[key] = grant
                            await self._update_device_permissions({key: grant})
                            verb = "granted" if grant else "revoked"
                            print(f"  [permissions] device {verb} {key}")
            except httpx.RequestError as exc:
                print(f"  [permissions] connection error: {exc}")

            await self._wait_or_shutdown(self.config.permission_sync_interval)

    # --
    # Provisioning
    # --

    def _try_restore(self) -> bool:
        creds = load_credentials(self.config.device_name)
        if creds and creds.get("device_id") and creds.get("api_key"):
            self._device_id = creds["device_id"]
            self._api_key = creds["api_key"]
            self.config.site_id = creds.get("site_id", self.config.site_id)
            print(f"  Restored credentials for device {self._device_id}")
            return True
        return False

    async def _provision(self) -> None:
        print("  Provisioning via bootstrap-provision ...")
        payload = {
            "site_id": self.config.site_id,
            "bootstrap_key": self.config.bootstrap_key,
            "device_name": self.config.device_name,
            "device_type": self.config.device_type,
            "os_details": self.config.os_details,
            "provisioning_source": "emulator",
        }
        resp = await self._http.post(
            f"{self._backend}/devices/bootstrap-provision", json=payload
        )
        if resp.status_code >= 400:
            body = resp.json()
            detail = body.get("detail", resp.text)
            raise RuntimeError(f"Provisioning failed ({resp.status_code}): {detail}")

        data = resp.json()["data"]
        self._device_id = data["device_id"]
        self._api_key = data["api_key"]
        self.config.site_id = data["site_id"]

        save_credentials(
            self.config.device_name,
            self.config.to_credentials(self._device_id, self._api_key),
        )
        print(f"  Provisioned device {self._device_id}")

        await self._register_dna()

    async def _register_dna(self) -> None:
        print("  Registering device DNA ...")
        payload = {
            "device_id": self.device_id,
            "mac_address": self.config.mock_mac,
            "local_ip": self.config.mock_ip,
            "os_details": self.config.os_details,
            "firmware_version": self.config.mock_firmware,
            "site_id": self.config.site_id,
            "device_name": self.config.device_name,
            "device_type": self.config.device_type,
            "device_source": "emulator",
            "device_token": self._push_token,
        }
        resp = await self._http.post(
            f"{self._backend}/agent/device-dna", json=payload, headers=self._headers()
        )
        if resp.status_code >= 400:
            print(
                f"  [dna] warning: registration returned {resp.status_code}: {resp.text[:120]}"
            )
        else:
            print(
                "  Registered DNA:"
                f" hostname={self.config.mock_hostname}"
                f", MAC={self.config.mock_mac}, IP={self.config.mock_ip}"
            )

    # --
    # Loops
    # --

    async def _heartbeat_loop(self) -> None:
        while not self._shutdown_event.is_set():
            try:
                payload = {
                    "device_id": self.device_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                resp = await self._http.post(
                    f"{self._backend}/agent/heartbeat",
                    json=payload,
                    headers=self._headers(),
                )
                if resp.status_code >= 400:
                    if not self._suspension_silencer(resp.status_code):
                        print(
                            f"  [heartbeat] error: {resp.status_code} {resp.text[:120]}"
                        )
                else:
                    self._suspension_silencer(resp.status_code)
                    print(
                        f"  [heartbeat] OK  ({datetime.now(timezone.utc).strftime('%H:%M:%S')})"
                    )
            except httpx.RequestError as exc:
                print(f"  [heartbeat] connection error: {exc}")

            await self._wait_or_shutdown(self.config.heartbeat_interval)

    async def _send_final_offline_heartbeat(self) -> None:
        """Best-effort final heartbeat marking the device OFFLINE on shutdown.

        A 403 means the device was already unpaired (lifecycle/credential
        revoked) — it is already OFFLINE, so this is expected and not an error.
        """
        try:
            payload = {
                "device_id": self.device_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "online": False,
            }
            resp = await self._http.post(
                f"{self._backend}/agent/heartbeat",
                json=payload,
                headers=self._headers(),
            )
            if resp.status_code == 403:
                print("  [heartbeat] device already offline (unpaired)")
            elif resp.status_code >= 400:
                print(f"  [heartbeat] final OFFLINE ack failed: {resp.status_code}")
            else:
                print("  [heartbeat] sent final OFFLINE signal")
        except Exception as exc:  # noqa: BLE001 - best-effort shutdown signal
            print(f"  [heartbeat] final OFFLINE signal failed: {exc}")

    async def _telemetry_loop(self) -> None:
        while not self._shutdown_event.is_set():
            try:
                metrics = self._metrics.sample()
                uptime_seconds = int(time.monotonic() - self._started)
                payload = {
                    "device_id": self.device_id,
                    **metrics,
                    "uptime_seconds": uptime_seconds,
                    "collection_interval_seconds": int(self.config.telemetry_interval),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                resp = await self._http.post(
                    f"{self._backend}/agent/telemetry",
                    json=payload,
                    headers=self._headers(),
                )
                if resp.status_code >= 400:
                    if not self._suspension_silencer(resp.status_code):
                        print(
                            f"  [telemetry] error: {resp.status_code} {resp.text[:120]}"
                        )
                else:
                    self._suspension_silencer(resp.status_code)
                    print(
                        "  [telemetry] OK"
                        f" cpu={metrics['cpu_usage']}%"
                        f" mem={metrics['memory_usage']}%"
                        f" disk={metrics['disk_usage']}%"
                        f" net={metrics['network_latency_ms']}ms"
                        f" uptime={uptime_seconds}s"
                    )
            except httpx.RequestError as exc:
                print(f"  [telemetry] connection error: {exc}")

            await self._wait_or_shutdown(self.config.telemetry_interval)

    def _next_log_entry(self, tick: int) -> tuple[str, str, str]:
        m = self._metrics.sample()
        info_entries = [
            ("info", "device", "Heartbeat acknowledged by HOMEPOT backend"),
            (
                "info",
                "telemetry",
                "Telemetry report sent"
                f" (cpu={m['cpu_usage']:.1f}%, mem={m['memory_usage']:.1f}%,"
                f" disk={m['disk_usage']:.1f}%)",
            ),
            ("info", "payment", "Payment gateway connection healthy"),
            ("info", "printer", "Receipt printer queue OK - 0 pending jobs"),
            ("info", "network", f"Network link up (eth0, {self.config.mock_ip})"),
            (
                "info",
                "device",
                f"Device DNA verified: hostname={self.config.mock_hostname}",
            ),
        ]
        warning_entries = [
            ("warning", "payment", "Payment gateway latency elevated (1.2s)"),
            ("warning", "printer", "Receipt printer paper low"),
            ("warning", "network", "WAN link flapping detected"),
            ("warning", "device", "Clock skew detected, resyncing NTP"),
        ]
        error_entries = [
            ("error", "payment", "Payment gateway timeout while authorising card"),
            ("error", "network", "Connection to backend lost, retrying"),
            ("error", "device", "Unhandled exception in checkout service"),
        ]

        if tick > 0 and tick % random.randint(10, 20) == 0:
            return random.choice(error_entries)
        if tick % random.randint(4, 8) == 0:
            return random.choice(warning_entries)
        return random.choice(info_entries)

    async def _logs_loop(self) -> None:
        tick = 0
        while not self._shutdown_event.is_set():
            try:
                level, category, message = self._next_log_entry(tick)
                payload = {
                    "device_id": self.device_id,
                    "level": level,
                    "category": category,
                    "message": message,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                resp = await self._http.post(
                    f"{self._backend}/agent/logs",
                    json=payload,
                    headers=self._headers(),
                )
                if resp.status_code >= 400:
                    print(f"  [logs] error: {resp.status_code} {resp.text[:120]}")
                else:
                    print(f"  [logs] {level}: {message[:60]}")
            except httpx.RequestError as exc:
                print(f"  [logs] connection error: {exc}")

            tick += 1
            await self._wait_or_shutdown(self.config.logs_interval)

    def _next_audit_entry(self, tick: int) -> tuple[str, str]:
        if tick == 0:
            return (
                "agent_started",
                f"HOMEPOT agent started on {self.config.mock_hostname}",
            )
        routine = [
            (
                "health_check_performed",
                "Routine health check completed (cpu, memory, disk, network)",
            ),
            ("config_update_applied", "Config updated: heartbeat interval set to 10s"),
            ("device_status_changed", "Device status changed from offline to online"),
            (
                "push_notification_sent",
                "Push notification delivered to employee device",
            ),
            ("api_access", "Authenticated agent API request completed successfully"),
        ]
        anomalies = [
            ("error_occurred", "Payment gateway timeout during card authorisation"),
            ("error_occurred", "Connection to backend lost and recovered"),
        ]
        if tick % random.randint(8, 15) == 0:
            return random.choice(anomalies)
        return random.choice(routine)

    async def _audit_loop(self) -> None:
        tick = 0
        while not self._shutdown_event.is_set():
            try:
                event_type, description = self._next_audit_entry(tick)
                payload = {
                    "device_id": self.device_id,
                    "event_type": event_type,
                    "description": description,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                resp = await self._http.post(
                    f"{self._backend}/agent/audit",
                    json=payload,
                    headers=self._headers(),
                )
                if resp.status_code >= 400:
                    print(f"  [audit] error: {resp.status_code} {resp.text[:120]}")
                else:
                    print(f"  [audit] {event_type}: {description[:60]}")
            except httpx.RequestError as exc:
                print(f"  [audit] connection error: {exc}")

            tick += 1
            await self._wait_or_shutdown(self.config.audit_interval)

    def _next_job_action(self) -> str:
        return random.choice(
            [
                "Update POS payment config",
                "Rotate API credentials",
                "Sync device time (NTP)",
                "Run diagnostic suite",
                "Update firmware",
                "Clear application cache",
                "Restart payment service",
                "Backup transaction log",
            ]
        )

    def _next_job_outcome(self) -> tuple[str, dict | None, str | None]:
        if random.random() < 0.8:
            return (
                "completed",
                {"message": "Job executed successfully", "exit_code": 0},
                None,
            )
        return (
            "failed",
            None,
            "Timeout waiting for payment gateway",
        )

    async def _create_job(self) -> str | None:
        action = self._next_job_action()
        payload = {
            "device_id": self.device_id,
            "action": action,
            "description": f"Automated background task: {action}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        resp = await self._http.post(
            f"{self._backend}/agent/jobs",
            json=payload,
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            print(f"  [jobs] create error: {resp.status_code} {resp.text[:120]}")
            return None
        data = resp.json().get("data", {})
        job_id = data.get("job_id")
        print(f"  [jobs] queued '{action}' ({str(job_id)[:8]}...)")
        return str(job_id) if job_id is not None else None

    async def _update_job(
        self,
        job_id: str,
        status: str,
        result: dict | None,
        error_message: str | None,
    ) -> None:
        payload = {
            "device_id": self.device_id,
            "status": status,
            "result": result,
            "error_message": error_message,
        }
        resp = await self._http.put(
            f"{self._backend}/agent/jobs/{job_id}",
            json=payload,
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            print(f"  [jobs] update error: {resp.status_code} {resp.text[:120]}")
        else:
            print(f"  [jobs] {str(job_id)[:8]} -> {status}")

    async def _jobs_loop(self) -> None:
        current_job: str | None = None
        while not self._shutdown_event.is_set():
            try:
                if current_job:
                    status, result, error = self._next_job_outcome()
                    await self._update_job(current_job, status, result, error)
                current_job = await self._create_job()
            except httpx.RequestError as exc:
                print(f"  [jobs] connection error: {exc}")

            await self._wait_or_shutdown(self.config.jobs_interval)

    async def _alerts_loop(self) -> None:
        while not self._shutdown_event.is_set():
            try:
                if random.random() < 0.4:
                    latency = round(random.uniform(250, 900), 1)
                    severity = "critical" if latency > 500 else "warning"
                    payload = {
                        "device_id": self.device_id,
                        "title": f"High Latency: {latency:.0f}ms",
                        "description": (
                            f"Network latency exceeded threshold: {latency:.0f}ms "
                            "observed on primary interface"
                        ),
                        "severity": severity,
                        "category": "network",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    }
                    resp = await self._http.post(
                        f"{self._backend}/agent/alert",
                        json=payload,
                        headers=self._headers(),
                    )
                    if resp.status_code >= 400:
                        print(f"  [alerts] error: {resp.status_code} {resp.text[:120]}")
                    else:
                        print(
                            f"  [alerts] injected '{payload['title']}'" f" ({severity})"
                        )
                else:
                    print("  [alerts] no anomaly this cycle")
            except httpx.RequestError as exc:
                print(f"  [alerts] connection error: {exc}")

            await self._wait_or_shutdown(self.config.alerts_interval)

    async def _command_poll_loop(self) -> None:
        while not self._shutdown_event.is_set():
            try:
                resp = await self._http.get(
                    f"{self._backend}/devices/pending", headers=self._headers()
                )
                if resp.status_code >= 400:
                    if not self._suspension_silencer(resp.status_code):
                        print(
                            f"  [commands] poll error: {resp.status_code} {resp.text[:120]}"
                        )
                    await self._wait_or_shutdown(self.config.command_poll_interval)
                    continue

                self._suspension_silencer(resp.status_code)

                commands = resp.json()
                if not commands:
                    print(
                        f"  [commands] none pending ({datetime.now(timezone.utc).strftime('%H:%M:%S')})"
                    )
                else:
                    print(f"  [commands] {len(commands)} pending")
                    for cmd in commands:
                        await self._handle_command(cmd)
            except httpx.RequestError as exc:
                print(f"  [commands] connection error: {exc}")

            # Wait for the poll interval, or wake earlier when a push wake-up
            # arrives (a queued command is waiting to be pulled).
            try:
                await asyncio.wait_for(
                    self._command_wake_event.wait(),
                    timeout=self.config.command_poll_interval,
                )
            except asyncio.TimeoutError:
                pass
            self._command_wake_event.clear()

    async def _push_loop(self) -> None:
        """Poll undelivered push notifications and model the delivery lifecycle.

        The dashboard sends non-executable notifications via the backend, which
        persists them as ``sent``. This loop picks them up and acks them so the
        lifecycle advances to ``delivered`` (with latency) exactly like a real
        push-capable agent.
        """
        while not self._shutdown_event.is_set():
            try:
                resp = await self._http.get(
                    f"{self._backend}/push/pending", headers=self._headers()
                )
                if resp.status_code >= 400:
                    if not self._suspension_silencer(resp.status_code):
                        print(
                            f"  [push] poll error: {resp.status_code} {resp.text[:120]}"
                        )
                    await self._wait_or_shutdown(self.config.push_poll_interval)
                    continue

                self._suspension_silencer(resp.status_code)

                body = resp.json()
                pushes = body.get("pushes", []) if isinstance(body, dict) else []
                if not pushes:
                    print(
                        f"  [push] none pending ({datetime.now(timezone.utc).strftime('%H:%M:%S')})"
                    )
                else:
                    print(f"  [push] {len(pushes)} pending")
                    for push in pushes:
                        try:
                            await self._deliver_push(push)
                        except (
                            Exception
                        ) as exc:  # noqa: BLE001 - never kill the push loop
                            print(
                                f"  [push] delivery error for {push.get('message_id', '?')}: {exc}"
                            )
            except httpx.RequestError as exc:
                print(f"  [push] connection error: {exc}")

            await self._wait_or_shutdown(self.config.push_poll_interval)

    async def _deliver_push(self, push: dict) -> None:
        message_id = push.get("message_id", "")
        payload = push.get("payload")
        payload = payload if isinstance(payload, dict) else {}
        title = payload.get("title") or "Push notification"
        body = payload.get("body") or ""
        channel = self._push_delivery_note("push")

        await asyncio.sleep(random.uniform(0.2, 1.5))
        failed = self._command_should_fail()
        received_at = datetime.now(timezone.utc).isoformat()
        ack = {
            "message_id": message_id,
            "device_id": self.device_id,
            "status": "failed" if failed else "delivered",
        }
        if not failed:
            ack["received_at"] = received_at
        else:
            ack["error_message"] = random.choice(
                [
                    "Client connection lost before delivery",
                    "Message dropped by push service",
                ]
            )

        resp = await self._http.post(
            f"{self._backend}/push/ack",
            json=ack,
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            print(
                f"  [push] ack failed for {message_id}: {resp.status_code} {resp.text[:120]}"
            )
            return

        note = f" [{channel}]" if channel else ""
        if failed:
            print(
                f"  [push] delivery FAILED for {message_id}{note}: {ack['error_message']}"
            )
        else:
            print(f"  [push] delivered {title!r}{note} ({message_id[:8]})")

        await self._report_push_log(payload, title, body, failed)

        # A command wake-up tells the command loop to poll /devices/pending now
        # instead of waiting out the poll interval (push-as-wake-up, pull-as-payload).
        if (payload.get("data") or {}).get("type") == "command_wakeup":
            print("  [push] command wake-up received — polling pending commands now")
            self._command_wake_event.set()

    async def _report_push_log(
        self, payload: dict, title: str, body: str, failed: bool
    ) -> None:
        extra = ""
        if body:
            extra = f" | {body[:120]}"
        if payload.get("action") and payload.get("action") != "notification":
            extra += f" | action={payload['action']}"
        message = (
            f"Push notification delivered: {title}{extra}"
            if not failed
            else f"Push notification delivery failed: {title}"
        )
        log_payload = {
            "device_id": self.device_id,
            "level": "error" if failed else "info",
            "category": "push",
            "message": message,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        resp = await self._http.post(
            f"{self._backend}/agent/logs",
            json=log_payload,
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            print(f"  [push] log failed: {resp.status_code} {resp.text[:120]}")
        else:
            print("  [push] delivery logged to Live Logs")

    async def _handle_command(self, cmd: dict) -> None:
        cid = cmd["command_id"]
        ctype = cmd["command_type"]
        note = self._push_delivery_note(ctype)
        print(
            f"  [commands] processing {ctype} ({cid})" + (f" [{note}]" if note else "")
        )

        try:
            if (
                ctype == "request_permission"
                and self.config.permission_consent_mode == "external"
            ):
                return

            payload = cmd.get("payload")
            denial: str | None
            if not await self._refresh_device_permissions():
                if ctype in (
                    "run_command",
                    "run_script",
                    "run_command_unprivileged",
                ):
                    denial = (
                        f"Permission revalidation failed for '{ctype}': "
                        "current Manage grant could not be confirmed"
                    )
                else:
                    denial = "Permission state unavailable"
            else:
                denial = self._permission_denial(ctype, payload)
            if denial:
                status_resp = await self._http.put(
                    f"{self._backend}/devices/{cid}/status",
                    json={"status": "failed", "result": {"error": denial}},
                    headers=self._headers(),
                )
                print(f"  [commands] rejected {ctype}: {denial}")
                if status_resp.status_code >= 400:
                    print(
                        f"  [commands] rejection update failed: {status_resp.status_code}"
                    )
                return

            ack_resp = await self._http.post(
                f"{self._backend}/devices/{self.device_id}/commands/{cid}/ack",
                headers=self._headers(),
            )
            if ack_resp.status_code >= 400:
                print(f"  [commands] ack failed for {cid}: {ack_resp.status_code}")
                return

            status_report = None
            if ctype == "status_request":
                status_report = self._status_report()

            simulated_result = self._simulate_command_result(
                ctype, status_report, payload
            )
            deferred = (
                simulated_result.get("status") == "sent"
                and bool(simulated_result.get("deferred"))
                and ctype in ("update_app", "rollback_app")
            )
            if deferred:
                payload_dict = payload if isinstance(payload, dict) else {}
                await self._report_command_log(ctype, payload_dict, simulated_result)
                await asyncio.sleep(2)
                sent_result = {
                    "status": "sent",
                    "result": simulated_result.get("result"),
                }
                status_resp = await self._http.put(
                    f"{self._backend}/devices/{cid}/status",
                    json=sent_result,
                    headers=self._headers(),
                )
                if status_resp.status_code >= 400:
                    print(
                        "  [commands] deferred status update failed"
                        f" for {cid}: {status_resp.status_code} "
                        f"{status_resp.text[:120]}"
                    )
                    return
                print(f"  [commands] {ctype} -> sent (deferred; {cid})")

                # The Android installer receiver reports the terminal result
                # after the native install completes; mimic that follow-up.
                await asyncio.sleep(2)
                terminal_result = self._deferred_update_terminal_result(ctype)
                if payload:
                    await self._report_command_log(ctype, payload, terminal_result)
                    await self._record_push_history(ctype, payload, terminal_result)
                status_resp = await self._http.put(
                    f"{self._backend}/devices/{cid}/status",
                    json=terminal_result,
                    headers=self._headers(),
                )
                if status_resp.status_code >= 400:
                    print(
                        "  [commands] terminal status update failed"
                        f" for {cid}: {status_resp.status_code} "
                        f"{status_resp.text[:120]}"
                    )
                else:
                    status = terminal_result.get("status", "completed")
                    print(f"  [commands] {ctype} -> {status} ({cid})")
                return

            if ctype == "status_request":
                await self._report_status_log(
                    status_report if status_report is not None else {}
                )
            elif ctype == "request_permission":
                payload_dict = payload if isinstance(payload, dict) else {}
                await self._apply_permission_result(simulated_result, payload_dict)
                await self._report_command_log(ctype, payload_dict, simulated_result)
            elif payload:
                await self._report_command_log(ctype, payload, simulated_result)
                await self._record_push_history(ctype, payload, simulated_result)
            await asyncio.sleep(2)

            status_resp = await self._http.put(
                f"{self._backend}/devices/{cid}/status",
                json=simulated_result,
                headers=self._headers(),
            )
            if status_resp.status_code >= 400:
                print(
                    "  [commands] status update failed"
                    f" for {cid}: {status_resp.status_code} {status_resp.text[:120]}"
                )
            else:
                status = simulated_result.get("status", "completed")
                print(f"  [commands] {ctype} -> {status} ({cid})")
        except httpx.RequestError as exc:
            print(f"  [commands] error processing {cid}: {exc}")

    def _format_uptime(self, seconds: float) -> str:
        total = int(seconds)
        parts: list[str] = []
        for label, divisor in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
            value, total = divmod(total, divisor)
            if parts or value or label == "s":
                parts.append(f"{value}{label}")
        return " ".join(parts)

    def _status_report(self) -> dict[str, object]:
        """Build a live status snapshot from the emulator's current state."""
        metrics = self._metrics.sample()
        return {
            "device_id": self.device_id,
            "device_name": self.config.device_name,
            "device_type": self.config.device_type,
            "status": "online",
            "connectivity_state": "online",
            "hostname": self.config.mock_hostname,
            "os_details": self.config.os_details,
            "push_channel": self._push_channel,
            "push_token": self._push_token,
            "local_ip": self.config.mock_ip,
            "mac_address": self.config.mock_mac,
            "firmware_version": self.config.mock_firmware,
            "uptime_seconds": round(time.monotonic() - self._started, 1),
            "cpu_usage": metrics["cpu_usage"],
            "memory_usage": metrics["memory_usage"],
            "disk_usage": metrics["disk_usage"],
            "network_latency_ms": metrics["network_latency_ms"],
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    async def _report_status_log(self, report: dict[str, object]) -> None:
        # CPU, memory, disk, and latency already appear as dashboard graphs;
        # keep Live Logs for context the graphs do not carry.
        payload = {
            "device_id": self.device_id,
            "level": "info",
            "category": "status",
            "message": (
                "Status report: ONLINE | uptime "
                f"{self._format_uptime(cast(float, report['uptime_seconds']))} | "
                f"fw {report['firmware_version']} | {report['local_ip']}"
            ),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        resp = await self._http.post(
            f"{self._backend}/agent/logs",
            json=payload,
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            print(
                f"  [commands] status log failed: {resp.status_code} {resp.text[:120]}"
            )
        else:
            print("  [commands] status report sent to Live Logs")

    async def _report_command_log(
        self, command_type: str, payload: dict[str, object], result: dict
    ) -> None:
        data = payload.get("data")
        data = data if isinstance(data, dict) else {}
        label = data.get("command") or command_type
        params = [
            f"{k}={v}"
            for k, v in data.items()
            if k not in ("command", "timestamp", "config_url", "config_version")
        ]
        res = result.get("result")
        outcome = (
            res.get("message")
            if isinstance(res, dict) and res.get("message")
            else result.get("status", "completed")
        )
        failed = result.get("status") not in ("completed", "sent")
        message = f"Command received: {label} ({command_type})"
        if params:
            message += " | " + " ".join(params)
        if outcome:
            message += f" | {outcome}"
        payload_log = {
            "device_id": self.device_id,
            "level": "error" if failed else "info",
            "category": "command",
            "message": message,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        resp = await self._http.post(
            f"{self._backend}/agent/logs",
            json=payload_log,
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            print(
                f"  [commands] command log failed: {resp.status_code} {resp.text[:120]}"
            )
        else:
            print("  [commands] command log sent to Live Logs")

    async def _record_push_history(
        self, command_type: str, payload: dict[str, object], result: dict
    ) -> None:
        data = payload.get("data")
        data = data if isinstance(data, dict) else {}
        label = data.get("command") or command_type
        failed = result.get("status") != "completed"
        if failed:
            change_reason = f"Push command {label} ({command_type}) failed"
        else:
            change_reason = f"Push command {label} ({command_type}) executed"
        record = {
            "device_id": self.device_id,
            "action": command_type,
            "parameter_name": f"push_command:{label}",
            "old_value": None,
            "new_value": {
                "command": label,
                "action": command_type,
                "version": data.get("config_version") or data.get("version") or "v1",
                "result": result.get("result"),
            },
            "success": not failed,
            "change_reason": change_reason,
        }
        resp = await self._http.post(
            f"{self._backend}/agent/config-history",
            json=record,
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            print(
                "  [commands] push history record failed:"
                f" {resp.status_code} {resp.text[:120]}"
            )
        else:
            print("  [commands] push history recorded")

    def _mock_processes(self) -> list[dict[str, object]]:
        """Return OS-appropriate mock process rows for list_processes."""
        family = self._family or "linux"
        if family == "windows":
            return [
                {"pid": 4, "name": "System", "cpu": 0.1, "memory": 0.2},
                {"pid": 812, "name": "svchost.exe", "cpu": 1.1, "memory": 4.2},
                {"pid": 2410, "name": "pos-svc.exe", "cpu": 2.8, "memory": 14.5},
            ]
        if family == "android":
            return [
                {"pid": 512, "name": "system_server", "cpu": 2.1, "memory": 18.4},
                {"pid": 4180, "name": "com.homepot.agent", "cpu": 1.2, "memory": 8.7},
                {
                    "pid": 4260,
                    "name": "com.homepot.agent:agent",
                    "cpu": 0.8,
                    "memory": 9.4,
                },
            ]
        if family == "macos":
            return [
                {"pid": 1, "name": "launchd", "cpu": 0.2, "memory": 1.1},
                {"pid": 118, "name": "pos-svc", "cpu": 2.4, "memory": 12.8},
                {"pid": 320, "name": "WindowServer", "cpu": 1.8, "memory": 9.3},
            ]
        return [
            {"pid": 1, "name": "systemd", "cpu": 0.2, "memory": 1.4},
            {"pid": 412, "name": "systemd-journald", "cpu": 0.4, "memory": 2.2},
            {"pid": 736, "name": "cron", "cpu": 0.1, "memory": 0.5},
            {"pid": 1180, "name": "pos-svc", "cpu": 2.4, "memory": 12.8},
            {"pid": 1422, "name": "sshd", "cpu": 0.3, "memory": 1.9},
        ]

    def _mock_drives(self) -> list[dict[str, object]]:
        """Return OS-appropriate mock mounted volumes for list_drives."""
        family = self._family or "linux"
        if family == "windows":
            specs = [
                ("C:", "C:\\", "NTFS", 256, 143, 113),
                ("D:", "D:\\", "NTFS", 512, 128, 384),
            ]
        elif family == "macos":
            specs = [
                ("/dev/disk3s1s1", "/", "apfs", 512, 182, 330),
                ("/dev/disk3s5", "/System/Volumes/Data", "apfs", 512, 182, 330),
            ]
        elif family == "android":
            specs = [
                ("/dev/block/dm-0", "/data", "ext4", 128, 74, 54),
                ("/dev/block/dm-12", "/storage/emulated", "fuse", 128, 74, 54),
            ]
        else:
            specs = [
                ("/dev/sda1", "/", "ext4", 64, 31, 33),
                ("/dev/sda2", "/var", "ext4", 128, 42, 86),
            ]
        drives: list[dict[str, object]] = []
        for device, mountpoint, fstype, total_gb, used_gb, free_gb in specs:
            total = total_gb * 1024**3
            used = used_gb * 1024**3
            free = free_gb * 1024**3
            drives.append(
                {
                    "device": device,
                    "mountpoint": mountpoint,
                    "fstype": fstype,
                    "total": total,
                    "used": used,
                    "free": free,
                    "percent": round(used / total * 100, 1),
                }
            )
        return drives

    def _mock_sessions(self) -> list[dict[str, object]]:
        """Return mock logged-in sessions for list_sessions."""
        family = self._family or "linux"
        now = datetime.now(timezone.utc).isoformat()
        if family == "windows":
            return [{"user": "pos", "terminal": "Console", "host": "", "started": now}]
        if family == "macos":
            return [{"user": "pos", "terminal": "console", "host": "", "started": now}]
        return [
            {
                "user": "pos",
                "terminal": "pts/0",
                "host": "192.168.1.50",
                "started": now,
            }
        ]

    def _mock_battery(self) -> dict[str, object]:
        """Return a mock battery snapshot for battery commands."""
        if self._family == "android":
            # Android's native BatteryManager snapshot includes the source key.
            return {
                "has_battery": True,
                "percent": 87.5,
                "charging": True,
                "seconds_left": None,
                "source": "android",
            }
        snapshot: dict[str, object] = {
            "has_battery": True,
            "percent": 87.5,
            "charging": True,
            "seconds_left": None,
        }
        if self._family == "windows":
            snapshot["windows_charge_percent"] = 88
        return snapshot

    def _mock_installed_programs(self) -> list[dict[str, object]]:
        """Return mock installed programs in the native per-OS result shape."""
        if self._family == "android":
            return [
                {
                    "name": "HOMEPOT Agent",
                    "package": "com.homepot.agent",
                    "version": MOCK_APP_VERSION,
                    "location": "/data/app/com.homepot.agent/base.apk",
                },
                {
                    "name": "HOMEPOT Phone",
                    "package": "com.homepot.phone",
                    "version": MOCK_APP_VERSION,
                    "location": "/data/app/com.homepot.phone/base.apk",
                },
            ]
        return [
            {
                "name": "HOMEPOT Agent",
                "version": MOCK_APP_VERSION,
                "location": "C:\\Program Files\\Homepot",
                "publisher": "HOMEPOT",
            },
            {
                "name": "HOMEPOT POS",
                "version": MOCK_APP_VERSION,
                "location": "C:\\Program Files\\Homepot POS",
                "publisher": "HOMEPOT",
            },
        ]

    @staticmethod
    def _looks_like_android_package(value: str) -> bool:
        """Return whether *value* has the shape of an Android package name."""
        parts = value.split(".")
        return len(parts) >= 2 and all(
            part and all(ch.isalnum() or ch == "_" for ch in part) for part in parts
        )

    def _resolve_android_app(self, value: str) -> str | None:
        """Resolve a package name or launcher label to a mock Android package."""
        candidate = value.strip()
        if not candidate:
            return None
        lower = candidate.lower()
        programs = self._mock_installed_programs()
        for app in programs:
            if str(app.get("package", "")).lower() == lower:
                return str(app["package"])
        if self._looks_like_android_package(candidate):
            return candidate
        for app in programs:
            if str(app.get("name", "")).lower() == lower:
                return str(app["package"])
        return None

    @staticmethod
    def _parse_program_args(value: object) -> list[str]:
        """Coerce a launch ``args`` value into an argv list like the agent."""
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item) for item in value]
        if isinstance(value, str):
            try:
                return shlex.split(value)
            except ValueError:
                return [value]
        return [str(value)]

    @staticmethod
    def _split_shell_statements(source: str) -> list[tuple[str, str]]:
        """Split shell source into ``(operator, statement)`` pairs.

        Handles ``;``, newlines, ``&&``, ``||``, quotes, backslash escapes, and
        ``#`` comments that begin a word. Pipes are approximated as sequential
        statements because the simulated commands do not produce streams.
        """
        statements: list[tuple[str, str]] = []
        buffer: list[str] = []
        pending_op = ";"
        quote: str | None = None
        at_word_start = True
        index = 0

        def flush() -> None:
            nonlocal pending_op
            text = "".join(buffer).strip()
            buffer.clear()
            if text:
                statements.append((pending_op, text))
            pending_op = ";"

        while index < len(source):
            ch = source[index]
            if quote is not None:
                buffer.append(ch)
                if quote == '"' and ch == "\\" and index + 1 < len(source):
                    buffer.append(source[index + 1])
                    index += 2
                    continue
                if ch == quote:
                    quote = None
                index += 1
                continue
            if ch in ("'", '"'):
                quote = ch
                buffer.append(ch)
                at_word_start = False
                index += 1
                continue
            if ch == "\\" and index + 1 < len(source):
                buffer.append(ch)
                buffer.append(source[index + 1])
                at_word_start = False
                index += 2
                continue
            if ch == "#" and at_word_start:
                while index < len(source) and source[index] != "\n":
                    index += 1
                continue
            if ch in (";", "\n"):
                flush()
                at_word_start = True
                index += 1
                continue
            if ch in ("&", "|") and index + 1 < len(source) and source[index + 1] == ch:
                flush()
                pending_op = ch + ch
                at_word_start = True
                index += 2
                continue
            if ch in ("&", "|"):
                flush()
                at_word_start = True
                index += 1
                continue
            buffer.append(ch)
            at_word_start = ch.isspace()
            index += 1

        flush()
        return statements

    def _system_info_result(self) -> dict[str, object]:
        """Return a hardware/OS inventory snapshot matching get_system_info."""
        family = self._family or "linux"
        if family == "windows":
            info: dict[str, object] = {
                "os": "Windows",
                "os_release": "11",
                "os_version": "10.0.22631",
                "arch": "AMD64",
                "processor": "Intel64 Family 6 Model 154 Stepping 3, GenuineIntel",
                "cpu_count": 8,
                "cpu_physical": 4,
                "cpu_freq_mhz": 2800.0,
                "total_memory_gb": 16.0,
                "serial": "HMPT-EMU-0004",
                "manufacturer": "HOMEPOT",
                "model": "POS Terminal",
                "gpu": "Intel(R) Iris(R) Xe Graphics",
            }
        elif family == "macos":
            info = {
                "os": "Darwin",
                "os_release": "24.0.0",
                "os_version": "Darwin Kernel Version 24.0.0",
                "arch": "arm64",
                "processor": "arm",
                "cpu_count": 8,
                "cpu_physical": 4,
                "cpu_freq_mhz": 3200.0,
                "total_memory_gb": 16.0,
            }
        elif family == "android":
            release = self.config.os_details.split()[-1]
            info = {
                "os": "Android",
                "os_release": release,
                "os_version": f"Android {release}",
                "arch": "aarch64",
                "processor": "aarch64",
                "cpu_count": 8,
                "cpu_physical": 8,
                "cpu_freq_mhz": 2400.0,
                "total_memory_gb": 8.0,
            }
        else:
            info = {
                "os": "Linux",
                "os_release": "6.8.0-45-generic",
                "os_version": "#45-Ubuntu SMP PREEMPT_DYNAMIC",
                "arch": "x86_64",
                "processor": "x86_64",
                "cpu_count": 4,
                "cpu_physical": 2,
                "cpu_freq_mhz": 2600.0,
                "total_memory_gb": 8.0,
            }
        info["hostname"] = self.config.mock_hostname
        info["boot_time"] = self._boot_time
        return info

    def _platform_label(self) -> str:
        """Return the platform label the real agent reports via platform.system."""
        family = self._family or "linux"
        if family == "windows":
            return "Windows"
        if family == "macos":
            return "Darwin"
        if family == "android":
            return "Android"
        return "Linux"

    def _mock_policy_path(self, filename: str) -> str:
        """Return the per-OS Homepot data path for a persisted policy file."""
        family = self._family or "linux"
        if family == "windows":
            return f"C:\\ProgramData\\Homepot\\{filename}"
        if family == "android":
            return f"/data/user/0/com.homepot.agent/files/{filename}"
        if family == "macos":
            return f"/Users/pos/Homepot/{filename}"
        return f"/home/pos/Homepot/{filename}"

    def _mock_temp_dir(self) -> str:
        """Return the per-OS temp directory used by cleanup/support bundles."""
        family = self._family or "linux"
        if family == "windows":
            return "C:\\Users\\pos\\AppData\\Local\\Temp"
        if family == "android":
            return "/data/user/0/com.homepot.agent/cache"
        if family == "macos":
            return "/var/folders/zz/emulator/T"
        return "/tmp"  # noqa: S108 - simulated Linux temp dir

    def _winget_command_text(self, command_type: str, package: object = None) -> str:
        """Return the winget command description used by the real agent."""
        flags = "--silent --accept-package-agreements " "--accept-source-agreements"
        name = str(package or "")
        if command_type == "install_program":
            return f"winget install -e --id '{name}' {flags} --scope machine"
        if command_type == "uninstall_program":
            return f"winget uninstall -e --id '{name}' --silent --scope machine"
        if command_type == "update_program":
            return f"winget upgrade -e --id '{name}' {flags} --scope machine"
        return f"winget upgrade --all {flags} --scope machine"

    def _service_command_text(
        self, command_type: str, service_name: str, action: str = ""
    ) -> str:
        family = self._family or "linux"
        if family == "windows":
            if command_type == "restart_service":
                return f"Restart-Service -Name '{service_name}'"
            mapping = {
                "start": f"Start-Service -Name '{service_name}'",
                "stop": f"Stop-Service -Name '{service_name}'",
                "enable": f"Set-Service -Name '{service_name}' -StartupType Automatic",
                "disable": f"Set-Service -Name '{service_name}' -StartupType Disabled",
            }
            return mapping.get(action, f"Set-Service -Name '{service_name}'")
        if family == "macos":
            target = f"system/{service_name}"
            if command_type == "restart_service":
                return f"launchctl kickstart -k '{target}'"
            mapping = {
                "start": f"launchctl kickstart '{target}'",
                "stop": f"launchctl kill SIGTERM '{target}'",
                "enable": f"launchctl enable '{target}'",
                "disable": f"launchctl disable '{target}'",
            }
            return mapping.get(action, f"launchctl enable '{target}'")
        if command_type == "restart_service":
            return f"systemctl restart '{service_name}'"
        return f"systemctl {action or 'start'} '{service_name}'"

    def _describe_config_update(self, data: dict[str, Any]) -> str:
        """Mirror the agent's ``_describe_config_update`` audit string."""
        family = self._family or "linux"
        android = family == "android"
        windows = family == "windows"
        parts: list[str] = []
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
        self, command_type: str, data: dict[str, Any]
    ) -> str:
        """Mirror the agent's ``_describe_executed_command`` audit string."""
        family = self._family or "linux"
        windows = family == "windows"
        macos = family == "macos"
        android = family == "android"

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
            return (
                "rundll32.exe user32.dll,LockWorkStation"
                if windows
                else "loginctl lock-session"
            )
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
            return self._service_command_text("set_service_state", str(name), action)
        if command_type == "update_config":
            return self._describe_config_update(data)
        if command_type == "set_app_policy" and android:
            return "DevicePolicyManager.setApplicationHidden (Android device owner)"
        if command_type == "set_screen_lock_policy" and android:
            return (
                "DevicePolicyManager.setMaximumTimeToLock / "
                "setRequiredPasswordComplexity (Android)"
            )
        if command_type == "restart_agent" and android:
            return (
                "AgentLifecycleResult.RESTART_REQUESTED (Android embedded supervisor)"
            )
        if command_type in ("install_program", "uninstall_program", "update_program"):
            package = data.get("package") or data.get("program_name") or ""
            return self._winget_command_text(command_type, package)
        if command_type == "upgrade_all_programs":
            return self._winget_command_text("upgrade_all_programs")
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
            return " ".join([str(path), *[str(a) for a in args]]).strip() or (
                "start_program"
            )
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
            return "health check (" + ", ".join(str(t) for t in tests) + ")"
        return _DESCRIPTIVE_COMMANDS.get(command_type, command_type)

    def _simulate_shell_line(self, line: str, elevated: bool) -> tuple[str, str, int]:
        """Return ``(stdout, stderr, exit_code)`` for one simulated shell line.

        Covers the common diagnostic/inspection commands used in Direct
        Connect so a Linux (or other OS) emulator reports plausible output in
        the same stdout/stderr/exit_code shape as the real agent.
        """
        family = self._family or "linux"
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            return "", "", 0
        try:
            parts = shlex.split(stripped)
        except ValueError as exc:
            return "", f"sh: syntax error: {exc}\n", 2
        if not parts:
            return "", "", 0
        cmd = parts[0]
        if cmd == "true" or cmd == ":":
            return "", "", 0
        if cmd == "false":
            return "", "", 1
        if cmd == "echo":
            args = parts[1:]
            newline = True
            while args and args[0] in ("-n", "-e", "-E"):
                if args[0] == "-n":
                    newline = False
                args = args[1:]
            text = " ".join(args)
            return text + ("\n" if newline else ""), "", 0
        if cmd == "cd":
            return "", "", 0
        if cmd == "pwd":
            if family == "linux":
                return ("/root\n" if elevated else "/home/pos\n"), "", 0
            if family == "macos":
                return ("/var/root\n" if elevated else "/Users/pos\n"), "", 0
            if family == "android":
                return "/data/user/0/com.homepot.agent\n", "", 0
            return "C:\\Users\\pos\n", "", 0
        if cmd == "whoami":
            if family == "windows":
                return ("nt authority\\system\n" if elevated else "pos\n"), "", 0
            if family == "android":
                return "u0_a235\n", "", 0
            return ("root\n" if elevated else "pos\n"), "", 0
        if cmd == "hostname":
            return f"{self.config.mock_hostname}\n", "", 0
        if cmd == "id":
            if family == "windows":
                user = "nt authority\\system" if elevated else "pos\\user"
                return f"{user}\n", "", 0
            if family == "android":
                return (
                    "uid=10235(u0_a235) gid=10235(u0_a235) "
                    "groups=10235(u0_a235) context=u:r:untrusted_app:s0:"
                    "c235,c256,c512,c768\n",
                    "",
                    0,
                )
            if family == "macos":
                return (
                    (
                        "uid=0(root) gid=0(wheel) groups=0(wheel)\n"
                        if elevated
                        else "uid=501(pos) gid=20(staff) groups=20(staff)\n"
                    ),
                    "",
                    0,
                )
            return (
                (
                    "uid=0(root) gid=0(root) groups=0(root)\n"
                    if elevated
                    else "uid=1000(pos) gid=1000(pos) groups=1000(pos)\n"
                ),
                "",
                0,
            )
        if cmd == "uname":
            if family == "linux":
                kernel = "Linux"
                release = "6.8.0-45-generic"
                detail = (
                    f"Linux {self.config.mock_hostname} {release} "
                    "#45-Ubuntu SMP PREEMPT_DYNAMIC x86_64 GNU/Linux\n"
                )
            elif family == "macos":
                kernel = "Darwin"
                release = "24.0.0"
                detail = (
                    f"Darwin {self.config.mock_hostname} {release} "
                    "Darwin Kernel Version 24.0.0: arm64\n"
                )
            elif family == "android":
                kernel = "Linux"
                release = "5.15.0-android"
                detail = (
                    f"Linux localhost {release} "
                    f"{self.config.mock_hostname} aarch64 Android\n"
                )
            else:
                kernel = release = "Windows"
                detail = "Microsoft Windows NT 10.0.22631.0\n"
            if len(parts) == 1:
                return f"{kernel}\n", "", 0
            if "-r" in parts:
                return f"{release}\n", "", 0
            return detail, "", 0
        if cmd == "cat" and len(parts) > 1 and parts[1] == "/etc/os-release":
            if family != "linux":
                return "", "cat: /etc/os-release: No such file or directory\n", 1
            return (
                'PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\n'
                'NAME="Debian GNU/Linux"\nVERSION_ID="12"\n',
                "",
                0,
            )
        if cmd == "cat" and len(parts) > 1 and parts[1] == "/etc/hostname":
            if family == "linux":
                return f"{self.config.mock_hostname}\n", "", 0
            return "", f"cat: {parts[1]}: No such file or directory\n", 1
        if cmd == "ls" or cmd == "dir":
            return "config.json  logs  pos-service\n", "", 0
        if cmd == "df":
            return (
                "Filesystem      Size  Used Avail Use% Mounted on\n"
                "/dev/sda1        64G  31G   33G  49% /\n"
                "/dev/sda2       128G  42G   86G  33% /var\n",
                "",
                0,
            )
        if cmd in ("ps", "tasklist"):
            lines = ["PID   COMMAND           CPU   MEM"]
            for proc in self._mock_processes():
                lines.append(
                    f"{proc['pid']:<5} {str(proc['name']):<17} "
                    f"{proc['cpu']:>4}  {proc['memory']:>4}"
                )
            return "\n".join(lines) + "\n", "", 0
        if cmd == "free" and family == "linux":
            return (
                "              total        used        free  available\n"
                "Mem:           7822        3104        1220        3950\n"
                "Swap:          2048           0        2048\n",
                "",
                0,
            )
        if cmd == "uptime":
            return (
                f" {datetime.now(timezone.utc).strftime('%H:%M:%S')} up 2:14,"
                "  1 user,  load average: 0.18, 0.22, 0.19\n",
                "",
                0,
            )
        if cmd == "ipconfig" and family == "windows":
            return (
                "\nWindows IP Configuration\n\n"
                "Ethernet adapter Ethernet:\n"
                f"   IPv4 Address. . . . . . . . . . . : {self.config.mock_ip}\n",
                "",
                0,
            )
        if cmd == "systemctl":
            if family != "linux":
                return "", "systemctl: command not found\n", 127
            if len(parts) >= 2 and parts[1] == "status":
                service = parts[2] if len(parts) > 2 else "homepot"
                return (
                    f"* {service}.service - {service}\n"
                    "   Loaded: loaded (/lib/systemd/system/"
                    f"{service}.service; enabled)\n"
                    "   Active: active (running)\n",
                    "",
                    0,
                )
            if len(parts) >= 2 and parts[1] in (
                "restart",
                "start",
                "stop",
                "enable",
                "disable",
            ):
                return "", "", 0
            return (
                "",
                f"systemctl: unknown operation '{parts[1] if len(parts) > 1 else ''}'\n",
                1,
            )
        if cmd == "journalctl" and family == "linux":
            event = self._mock_system_log_events(10)[0]
            return (
                f"{event['time']} {event['source']}: {event['message']}\n",
                "",
                0,
            )
        if cmd == "loginctl" and family == "linux":
            if len(parts) > 1 and parts[1] == "lock-session":
                return "", "", 0
            return "SESSION UID USER SEAT TTY\n  2   1000 pos  seat0 pts/0\n", "", 0
        if cmd == "date":
            return (
                datetime.now(timezone.utc).strftime("%a %b %d %H:%M:%S UTC %Y") + "\n",
                "",
                0,
            )
        if cmd == "getprop" and family == "android":
            prop = parts[1] if len(parts) > 1 else "ro.build.version.release"
            values = {
                "ro.build.version.release": "14",
                "ro.product.model": "HOMEPOT Phone",
                "ro.product.manufacturer": "HOMEPOT",
            }
            return values.get(prop, "") + "\n", "", 0
        return "", f"sh: 1: {cmd}: not found\n", 127

    def _mock_system_log_events(self, count: int) -> list[dict[str, object]]:
        """Return simulated OS error/warning events for tail_system_log."""
        now = datetime.now(timezone.utc).isoformat()
        if self._family == "windows":
            source = "EventLog"
        elif self._family == "macos":
            source = "unified-log"
        else:
            source = "journalctl"
        events: list[dict[str, object]] = [
            {
                "time": now,
                "level": "warning",
                "source": source,
                "message": "Simulated warning event from emulator",
            }
        ]
        return events[: max(1, count)]

    def _simulate_shell_result(self, source: str, *, elevated: bool) -> dict:
        """Return a shell command result matching the agent's stdout/stderr shape."""
        statements = self._split_shell_statements(source)
        stdout_parts: list[str] = []
        stderr_parts: list[str] = []
        exit_code = 0
        for index, (operator, statement) in enumerate(statements):
            if index > 0:
                if operator == "&&" and exit_code != 0:
                    continue
                if operator == "||" and exit_code == 0:
                    continue
            out, err, code = self._simulate_shell_line(statement, elevated)
            stdout_parts.append(out)
            stderr_parts.append(err)
            exit_code = code
        stdout = "".join(stdout_parts)
        stderr = "".join(stderr_parts)
        truncated = len(stdout) > MAX_COMMAND_OUTPUT or len(stderr) > MAX_COMMAND_OUTPUT
        return {
            "status": "completed" if exit_code == 0 else "failed",
            "result": {
                "exit_code": exit_code,
                "stdout": stdout[-MAX_COMMAND_OUTPUT:],
                "stderr": stderr[-MAX_COMMAND_OUTPUT:],
                "truncated": truncated,
                "command_executed": source,
            },
        }

    def _simulate_command_result(
        self,
        command_type: str,
        status_report: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict:
        result = self._simulate_command_result_impl(
            command_type, status_report, payload
        )
        if command_type in ("status_request", "request_permission"):
            return result
        body = result.get("result")
        if isinstance(body, dict) and "command_executed" not in body:
            data = self._payload_data(payload)
            body["command_executed"] = self._describe_executed_command(
                command_type, data
            )
        return result

    def _simulate_command_result_impl(
        self,
        command_type: str,
        status_report: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict:
        if command_type == "status_request":
            return {
                "status": "completed",
                "result": (
                    status_report
                    if status_report is not None
                    else self._status_report()
                ),
            }

        data = self._payload_data(payload)
        family = self._family or "linux"

        if command_type == "request_permission":
            permission = data.get("permission")
            if not permission or permission not in ALL_PERMISSION_KEYS:
                return self._fail_result(
                    "Permission request failed",
                    f"Unknown permission: {permission!r}",
                )
            if not self._capabilities.get(permission, False):
                return self._fail_result(
                    "Permission request failed",
                    f"Permission '{permission}' is not supported by this OS",
                )

            action = data.get("action", "grant")
            if action == "revoke":
                granted = False
                message = f"Permission '{permission}' revoked by request"
            elif action == "deny":
                granted = False
                self._granted[permission] = False
                message = f"Consent refused for '{permission}'"
            else:
                granted = self._consent_for_request()
                self._granted[permission] = granted
                message = (
                    f"Permission '{permission}' "
                    f"{'granted' if granted else 'denied by user'}"
                )
            return {
                "status": "completed",
                "result": {
                    "permission": permission,
                    "action": action,
                    "granted": granted,
                    "message": message,
                },
            }

        if command_type == "update_config":
            if self._command_should_fail():
                return self._fail_result(
                    "Configuration update failed",
                    random.choice(
                        [
                            "Configuration download failed: Connection timeout",
                            "Configuration validation failed: "
                            "Invalid payment gateway settings",
                        ]
                    ),
                )
            self._config_version = str(
                data.get("config_version") or self._config_version
            )
            params = {
                k: v
                for k, v in data.items()
                if k not in ("command", "timestamp", "config_url", "config_version")
            }
            self._applied_config = dict(params)

            applied_keys: list[str] = []
            results: dict[str, object] = {}
            remaining = dict(data)
            if "url" in remaining:
                applied_keys.append("firmware")
                url = remaining.get("url")
                if not isinstance(url, str) or not url.strip():
                    results["firmware"] = {
                        "status": "failed",
                        "message": "firmware 'url' is required",
                    }
                elif ":" not in url or url.split(":", 1)[0].lower() not in (
                    "http",
                    "https",
                ):
                    scheme = url.split(":", 1)[0].lower() if ":" in url else ""
                    results["firmware"] = {
                        "status": "failed",
                        "message": f"unsupported firmware URL scheme: {scheme}",
                    }
                else:
                    checksum = remaining.get("checksum")
                    expected = None
                    if isinstance(checksum, str):
                        candidate = checksum.strip()
                        if candidate.lower().startswith("sha256:"):
                            candidate = candidate[7:]
                        if len(candidate) == 64 and all(
                            ch in "0123456789abcdefABCDEF" for ch in candidate
                        ):
                            expected = candidate.lower()
                    results["firmware"] = {
                        "status": "downloaded",
                        "version": remaining.get("version"),
                        "size": 1048576,
                        "sha256": expected or ("0" * 64),
                        "checksum_verified": expected is not None,
                        "message": (
                            "firmware downloaded and checksum verified "
                            "(staged for review; applying the firmware is "
                            "device-specific and not performed here)"
                            if expected is not None
                            else "firmware downloaded (staged for review; "
                            "applying the firmware is device-specific and "
                            "not performed here)"
                        ),
                    }
                remaining = {
                    k: v
                    for k, v in remaining.items()
                    if k not in ("url", "checksum", "version")
                }

            for key, value in remaining.items():
                applied_keys.append(key)
                if family == "android":
                    if key in ("volume", "brightness"):
                        valid = (
                            not isinstance(value, bool)
                            and isinstance(value, (int, float))
                            and 0 <= int(value) <= 100
                        )
                        if not valid:
                            results[key] = {
                                "status": "failed",
                                "error": "'percent' must be an integer between 0 and 100",
                            }
                            continue
                        pct = int(value)
                        if key == "volume":
                            results[key] = {
                                "status": "applied",
                                "message": f"volume set to {pct}%",
                                "method": "AudioManager.setStreamVolume",
                                "verification": {
                                    "before": 50,
                                    "after": pct,
                                    "target": pct,
                                    "verified": True,
                                },
                            }
                        else:
                            results[key] = {
                                "status": "applied",
                                "message": f"brightness set to {pct}%",
                                "method": "DevicePolicyManager.setSystemSetting",
                                "verification": {
                                    "before": 50,
                                    "after": pct,
                                    "target": pct,
                                    "verified": True,
                                },
                            }
                    else:
                        results[key] = {
                            "status": "unsupported",
                            "message": (
                                f"no Android action is defined for '{key}' "
                                "(platform: Android)"
                            ),
                        }
                    continue

                if key not in ("volume", "brightness"):
                    results[key] = {
                        "status": "unsupported",
                        "message": "no OS action is defined for this key on this device",
                    }
                    continue

                try:
                    pct = max(0, min(100, int(value)))
                except (TypeError, ValueError) as exc:
                    results[key] = {"status": "error", "message": str(exc)}
                    continue

                if family == "windows":
                    if key == "volume":
                        results[key] = {
                            "status": "applied",
                            "message": f"volume set to {pct}%",
                            "verification": {
                                "before": 50,
                                "after": pct,
                                "target": pct,
                                "verified": True,
                                "was_muted": False,
                                "is_muted_after": False,
                            },
                        }
                    else:
                        results[key] = {
                            "status": "applied",
                            "message": f"brightness set to {pct}% (via dxva2)",
                            "exit_code": 0,
                            "stdout": "",
                            "stderr": "",
                            "verification": {
                                "before": pct,
                                "after": pct,
                                "target": pct,
                                "verified": True,
                            },
                        }
                else:
                    # Linux/macOS apply volume/brightness through helper argv.
                    results[key] = {"status": "applied"}

            status = "completed"
            if any(
                isinstance(result, dict) and result.get("status") in ("failed", "error")
                for result in results.values()
            ):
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
                    "command_executed": self._describe_config_update(data),
                },
            }

        if command_type == "health_check":
            requested = data.get("tests") or ["network", "storage", "memory"]
            if isinstance(requested, str):
                requested = [requested]
            if not isinstance(requested, (list, tuple)):
                requested = [requested]
            names = [str(test) for test in requested]
            simulate_failure = self._command_should_fail()
            test_results: dict[str, object] = {}
            all_pass = True
            for index, name in enumerate(names):
                failed = simulate_failure and index == 0
                if name in ("cpu", "memory", "storage"):
                    value = round(random.uniform(5.0, 65.0), 1)
                    test_results[name] = {
                        "status": "fail" if failed else "pass",
                        "value": value,
                    }
                elif name == "network":
                    test_results[name] = {
                        "status": "fail" if failed else "pass",
                        "value": "unreachable" if failed else "ok",
                    }
                else:
                    test_results[name] = {
                        "status": "fail",
                        "error": f"unknown test: {name}",
                    }
                if test_results[name]["status"] != "pass":  # type: ignore[index]
                    all_pass = False
            return {
                "status": "completed" if all_pass else "failed",
                "result": {
                    "message": (
                        "health check completed"
                        if all_pass
                        else "one or more diagnostics failed"
                    ),
                    "results": test_results,
                    "command_executed": "health check (" + ", ".join(names) + ")",
                },
            }

        if command_type in ("run_command", "run_script", "run_command_unprivileged"):
            if family == "android" and command_type != "run_command_unprivileged":
                return self._fail_result(
                    f"{command_type} failed",
                    "Elevated command/script execution is not supported on "
                    "Android; the managed agent runs unprivileged.",
                )
            key = "script" if command_type == "run_script" else "command"
            source = data.get(key)
            if not isinstance(source, str) or not source.strip():
                return self._fail_result(
                    f"{command_type} failed",
                    f"A non-empty '{key}' value is required",
                )
            if command_type != "run_command_unprivileged" and (
                "timeout_seconds" in data
            ):
                try:
                    int(cast(Any, data.get("timeout_seconds")))
                except (TypeError, ValueError):
                    return self._fail_result(
                        f"{command_type} failed",
                        "timeout_seconds must be an integer",
                    )
            return self._simulate_shell_result(
                source, elevated=command_type != "run_command_unprivileged"
            )

        if command_type == "restart_service":
            if family == "android":
                return self._fail_result(
                    "Service restart failed",
                    "restart_service is not supported on Android",
                )
            service_name = data.get("service_name")
            if not isinstance(service_name, str) or not service_name.strip():
                return self._fail_result(
                    "Service restart failed", "'service_name' is required"
                )
            service_name = service_name.strip()
            if self._command_should_fail():
                return self._fail_result(
                    "Service restart failed",
                    f"Failed to restart service '{service_name}'",
                )
            command_text = self._service_command_text(command_type, service_name)
            return {
                "status": "completed",
                "result": {
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "truncated": False,
                    "command_executed": command_text,
                },
            }

        if command_type == "set_service_state":
            if family == "android":
                return self._fail_result(
                    "Service state change failed",
                    "set_service_state is not supported on Android",
                )
            service_name = data.get("service_name")
            action = str(data.get("action") or "").strip().lower()
            if not isinstance(service_name, str) or not service_name.strip():
                return self._fail_result(
                    "Service state change failed", "'service_name' is required"
                )
            if action not in ("start", "stop", "enable", "disable"):
                return self._fail_result(
                    "Service state change failed",
                    "'action' must be one of: start, stop, enable, disable",
                )
            service_name = service_name.strip()
            if self._command_should_fail():
                return self._fail_result(
                    "Service state change failed",
                    f"Failed to {action} service '{service_name}'",
                )
            command_text = self._service_command_text(
                command_type, service_name, action
            )
            return {
                "status": "completed",
                "result": {
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "truncated": False,
                    "command_executed": command_text,
                },
            }

        if command_type == "lock_screen":
            if self._command_should_fail():
                return self._fail_result(
                    "Screen lock failed", "lock screen failed: session lock rejected"
                )
            result: dict[str, object] = {"message": "screen locked"}
            if family == "windows":
                command_text = "rundll32.exe user32.dll,LockWorkStation"
            elif family == "android":
                command_text = "DevicePolicyManager.lockNow() (Android device admin)"
                result["method"] = "DevicePolicyManager.lockNow"
            else:
                # Matches _describe_executed_command, which describes macOS
                # lock_screen through the same loginctl audit string.
                command_text = "loginctl lock-session"
            result["command_executed"] = command_text
            return {"status": "completed", "result": result}

        if command_type == "get_system_info":
            result = self._system_info_result()
            result["command_executed"] = "collect a hardware/OS inventory snapshot"
            return {"status": "completed", "result": result}

        if command_type == "tail_system_log":
            if family == "android":
                return self._fail_result(
                    "System log read failed",
                    "tail_system_log is not supported on Android; system log "
                    "access is not available through the Android agent",
                )
            try:
                lines = max(1, min(int(data.get("lines", 50)), 500))
            except (TypeError, ValueError):
                lines = 50
            events = self._mock_system_log_events(lines)
            return {
                "status": "completed",
                "result": {
                    "count": len(events),
                    "events": events,
                    "command_executed": "read recent OS error/warning events",
                },
            }

        if command_type == "list_processes":
            if self._command_should_fail():
                return self._fail_result(
                    "Process listing failed", "Unable to read process table"
                )
            try:
                max_results = max(1, min(int(data.get("max_results", 50)), 500))
            except (TypeError, ValueError):
                max_results = 50
            sort_by = str(data.get("sort_by") or "cpu")
            include_memory = bool(data.get("include_memory", True))
            processes = self._mock_processes()
            processes.sort(
                key=lambda p: float(cast(float, p.get(sort_by) or 0.0)),
                reverse=True,
            )
            for proc in processes:
                if not include_memory:
                    proc["memory"] = None
            processes = processes[:max_results]
            return {
                "status": "completed",
                "result": {
                    "count": len(processes),
                    "processes": processes,
                    "command_executed": "list running processes",
                },
            }

        if command_type == "list_connections":
            if self._command_should_fail():
                return self._fail_result(
                    "Connection listing failed", "Unable to read network table"
                )
            connections = [
                {
                    "pid": 1180,
                    "status": "ESTABLISHED",
                    "laddr": "192.168.1.100:51234",
                    "raddr": "192.168.1.176:8000",
                },
                {
                    "pid": 412,
                    "status": "LISTEN",
                    "laddr": "0.0.0.0:22",
                    "raddr": None,
                },
                {
                    "pid": 736,
                    "status": "ESTABLISHED",
                    "laddr": "192.168.1.100:53",
                    "raddr": "8.8.8.8:53",
                },
            ]
            state_filter = data.get("filter_state")
            if state_filter and state_filter != "ALL":
                connections = [c for c in connections if c["status"] == state_filter]
            try:
                limit = max(1, min(int(data.get("limit", 100)), 1000))
            except (TypeError, ValueError):
                limit = 100
            return {
                "status": "completed",
                "result": {
                    "count": len(connections),
                    "connections": connections[:limit],
                    "command_executed": "list network connections",
                },
            }

        if command_type == "list_drives":
            drives = self._mock_drives()
            return {
                "status": "completed",
                "result": {
                    "count": len(drives),
                    "drives": drives,
                    "command_executed": "list mounted drives and free space",
                },
            }

        if command_type == "list_sessions":
            if family == "android":
                return self._fail_result(
                    "Session listing failed",
                    "list_sessions is not supported on Android; Android apps "
                    "cannot enumerate interactive OS sessions",
                )
            sessions = self._mock_sessions()
            return {
                "status": "completed",
                "result": {
                    "count": len(sessions),
                    "sessions": sessions,
                    "command_executed": "list users logged into the device",
                },
            }

        if command_type == "scan_filesystem":
            if self._command_should_fail():
                return self._fail_result(
                    "Filesystem scan failed", "Permission denied on scan root"
                )
            scan_path = str(data.get("path") or "/")
            try:
                max_depth = max(1, min(int(data.get("max_depth", 2)), 10))
            except (TypeError, ValueError):
                max_depth = 2
            include_sizes = bool(data.get("include_sizes", True))
            sep = "\\" if family == "windows" else "/"

            def _join(base: str, name: str) -> str:
                return f"{base}{name}" if base.endswith(sep) else f"{base}{sep}{name}"

            entries: list[dict[str, object]] = []

            def _entry(path: str, kind: str, size: int | None) -> dict[str, object]:
                entry: dict[str, object] = {"path": path, "type": kind}
                if include_sizes:
                    entry["size"] = size
                return entry

            logs_dir = _join(scan_path, "logs")
            entries.append(_entry(logs_dir, "directory", None))
            entries.append(
                _entry(
                    _join(scan_path, "config.json"),
                    "file",
                    2048 if include_sizes else None,
                )
            )
            if max_depth > 1:
                entries.append(
                    _entry(
                        _join(logs_dir, "app.log"),
                        "file",
                        65536 if include_sizes else None,
                    )
                )
            return {
                "status": "completed",
                "result": {
                    "count": len(entries),
                    "root": scan_path,
                    "truncated": len(entries) >= 200,
                    "entries": entries,
                    "command_executed": "scan filesystem",
                },
            }

        if command_type == "restart":
            if self._command_should_fail():
                return self._fail_result(
                    "Device restart failed", "restart failed: restart request rejected"
                )
            if family == "android":
                return {
                    "status": "completed",
                    "result": {
                        "message": "reboot scheduled",
                        "delay_seconds": 5,
                        "method": "DevicePolicyManager.reboot",
                        "command_executed": (
                            "DevicePolicyManager.reboot() (Android device owner)"
                        ),
                    },
                }
            command_text = (
                "shutdown /r /t 0" if family == "windows" else "shutdown -r now"
            )
            return {
                "status": "completed",
                "result": {
                    "message": "restart initiated",
                    "command_executed": command_text,
                },
            }

        if command_type == "shutdown":
            if family == "android":
                return self._fail_result(
                    "Device shutdown failed",
                    "shutdown is not supported on Android; the managed agent "
                    "cannot control device power.",
                )
            if self._command_should_fail():
                return self._fail_result(
                    "Device shutdown failed",
                    "shutdown failed: shutdown request rejected",
                )
            command_text = (
                "shutdown /s /t 0" if family == "windows" else "shutdown -h now"
            )
            return {
                "status": "completed",
                "result": {
                    "message": "shutdown initiated",
                    "command_executed": command_text,
                },
            }

        if command_type == "restart_agent":
            return {
                "status": "completed",
                "result": {
                    "message": "restart initiated",
                    "command_executed": (
                        "AgentLifecycleResult.RESTART_REQUESTED "
                        "(Android embedded supervisor)"
                        if family == "android"
                        else "restart the agent process"
                    ),
                },
            }

        if command_type == "update_app":
            message = "update initiated"
            if family == "android":
                return {
                    "status": "sent",
                    "deferred": True,
                    "result": {"message": message},
                }
            return {
                "status": "completed",
                "result": {
                    "message": message,
                    "command_executed": "update the User App to the latest release",
                },
            }

        if command_type == "rollback_app":
            message = "rollback initiated"
            if family == "android":
                return {
                    "status": "sent",
                    "deferred": True,
                    "result": {"message": message},
                }
            return {
                "status": "completed",
                "result": {
                    "message": message,
                    "command_executed": "roll back the User App to the previous release",
                },
            }

        if command_type == "get_battery_status":
            battery = self._mock_battery()
            battery["command_executed"] = "read battery charge and charging state"
            return {"status": "completed", "result": battery}

        if command_type == "set_battery_alert":
            threshold_raw = data.get("threshold_percent")
            threshold: int | None = None
            if threshold_raw is not None:
                try:
                    threshold = int(threshold_raw)
                except (TypeError, ValueError):
                    return self._fail_result(
                        "Battery alert failed",
                        "threshold_percent must be an integer",
                    )
                if threshold < 1 or threshold > 100:
                    return self._fail_result(
                        "Battery alert failed",
                        "threshold_percent must be between 1 and 100",
                    )

            action = str(data.get("action", "notify")).lower()
            if action not in ("notify", "shutdown", "log"):
                return self._fail_result(
                    "Battery alert failed",
                    "action must be 'notify', 'shutdown', or 'log', " f"got '{action}'",
                )

            interval = 5
            interval_raw = data.get("check_interval_minutes")
            if interval_raw is not None:
                try:
                    interval = int(interval_raw)
                except (TypeError, ValueError):
                    return self._fail_result(
                        "Battery alert failed",
                        "check_interval_minutes must be an integer",
                    )
                if interval < 1 or interval > 1440:
                    return self._fail_result(
                        "Battery alert failed",
                        "check_interval_minutes must be between 1 and 1440",
                    )

            if threshold is None:
                return self._fail_result(
                    "Battery alert failed", "threshold_percent is required"
                )

            battery = self._mock_battery()
            percent = float(cast(float, battery.get("percent") or 0.0))
            return {
                "status": "completed",
                "result": {
                    "threshold_percent": threshold,
                    "action": action,
                    "check_interval_minutes": interval or 5,
                    "current_battery_percent": percent,
                    "alert_triggered": percent <= threshold,
                    "policy_applied": True,
                    "policy_path": self._mock_policy_path("battery_alert_policy.json"),
                    "platform": self._platform_label(),
                    "command_executed": "configure battery low-charge alert threshold",
                },
            }

        if command_type == "set_app_policy":
            mode = str(data.get("mode", "blocklist")).lower()
            if mode not in ("blocklist", "allowlist"):
                return self._fail_result(
                    "App policy failed",
                    f"mode must be 'blocklist' or 'allowlist', got '{mode}'",
                )
            apps = data.get("apps", [])
            if not isinstance(apps, list) or not apps:
                return self._fail_result(
                    "App policy failed", "apps must be a non-empty list"
                )
            normalized: list[dict[str, object]] = []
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
            if family == "android":
                requested_packages: list[str] = []
                unresolved: list[str] = []
                for app in normalized:
                    raw_pkg = app.get("package")
                    raw_name = app.get("name") or app.get("process")
                    candidate = (
                        str(raw_pkg).strip()
                        if isinstance(raw_pkg, str) and raw_pkg.strip()
                        else (
                            str(raw_name).strip()
                            if isinstance(raw_name, str) and raw_name.strip()
                            else ""
                        )
                    )
                    if not candidate:
                        unresolved.append("(empty app entry)")
                        continue
                    resolved = self._resolve_android_app(candidate)
                    if resolved is None:
                        unresolved.append(candidate)
                    elif resolved not in requested_packages:
                        requested_packages.append(resolved)
                if unresolved:
                    return self._fail_result(
                        "App policy failed",
                        "Unknown Android app(s): "
                        + ", ".join(unresolved)
                        + ". Use package names from List Installed Programs.",
                    )
                protected = {"com.homepot.agent", "com.android.systemui"}
                if mode == "blocklist":
                    refused = [pkg for pkg in requested_packages if pkg in protected]
                    if refused:
                        return self._fail_result(
                            "App policy failed",
                            "Refusing to hide protected package(s): "
                            + ", ".join(refused),
                        )
                    hidden = list(requested_packages)
                else:
                    allowed = set(requested_packages)
                    hidden = [
                        str(app["package"])
                        for app in self._mock_installed_programs()
                        if app.get("package")
                        and str(app["package"]) not in allowed
                        and str(app["package"]) != "com.homepot.agent"
                        and str(app["package"]) not in protected
                    ]
                native_result: dict[str, object] = {
                    "mode": mode,
                    "hidden": hidden,
                    "unhidden": [],
                    "failed": [],
                    "hidden_count": len(hidden),
                    "managed_count": len(hidden),
                    "scope": (
                        "non_system_user_apps"
                        if mode == "allowlist"
                        else "requested_packages"
                    ),
                    "method": "DevicePolicyManager.setApplicationHidden",
                    "apps_configured": len(normalized),
                    "policy_applied": True,
                    "policy_path": self._mock_policy_path("app_policy.json"),
                    "platform": "Android",
                    "command_executed": (
                        "DevicePolicyManager.setApplicationHidden "
                        "(Android device owner)"
                    ),
                }
                return {"status": "completed", "result": native_result}

            result_dict: dict[str, object] = {
                "mode": mode,
                "apps_configured": len(normalized),
                "apps_blocked_running": 0,
                "killed_processes": [],
                "policy_applied": True,
                "policy_path": self._mock_policy_path("app_policy.json"),
                "platform": self._platform_label(),
                "command_executed": "configure application allow/block list",
            }
            if family == "windows" and mode == "blocklist":
                result_dict["method"] = "process_block"
            return {"status": "completed", "result": result_dict}

        if command_type == "set_screen_lock_policy":
            timeout_minutes = data.get("timeout_minutes")
            if timeout_minutes is not None:
                try:
                    timeout_minutes = int(timeout_minutes)
                except (TypeError, ValueError):
                    return self._fail_result(
                        "Screen lock policy failed",
                        "timeout_minutes must be an integer",
                    )
                if timeout_minutes < 0 or timeout_minutes > 1440:
                    return self._fail_result(
                        "Screen lock policy failed",
                        "timeout_minutes must be between 0 and 1440",
                    )
            require_password = data.get("require_password")
            if require_password is not None:
                require_password = bool(require_password)
            if timeout_minutes is None and require_password is None:
                return self._fail_result(
                    "Screen lock policy failed",
                    "at least one of timeout_minutes or require_password "
                    "must be provided",
                )
            if family not in ("windows", "android"):
                host_label = "macOS" if family == "macos" else "Linux"
                return self._fail_result(
                    "Screen lock policy failed",
                    f"set_screen_lock_policy is not supported on {host_label}; "
                    "enforced screen-lock policy is supported on Windows and "
                    "Android only",
                )
            applied: dict[str, object] = {}
            if timeout_minutes is not None:
                applied["timeout_minutes"] = timeout_minutes
            if require_password is not None:
                applied["require_password"] = require_password
            if family == "android":
                native_lock: dict[str, object] = {}
                if timeout_minutes is not None:
                    native_lock["timeout_minutes"] = timeout_minutes
                    native_lock["maximum_time_to_lock_ms"] = timeout_minutes * 60000
                    native_lock["timeout_method"] = (
                        "DevicePolicyManager.setMaximumTimeToLock"
                    )
                if require_password is not None:
                    native_lock["password_complexity"] = (
                        65536 if require_password else 0
                    )
                    native_lock["password_method"] = (
                        "DevicePolicyManager.setRequiredPasswordComplexity"
                    )
                    native_lock["require_password"] = require_password
                native_lock["method"] = "DevicePolicyManager screen lock policy"
                native_lock.update(
                    {
                        "applied": applied,
                        "policy_applied": True,
                        "policy_path": self._mock_policy_path(
                            "screen_lock_policy.json"
                        ),
                        "platform": "Android",
                        "command_executed": (
                            "DevicePolicyManager.setMaximumTimeToLock / "
                            "setRequiredPasswordComplexity (Android)"
                        ),
                    }
                )
                return {"status": "completed", "result": native_lock}
            return {
                "status": "completed",
                "result": {
                    "applied": applied,
                    "policy_applied": True,
                    "policy_path": self._mock_policy_path("screen_lock_policy.json"),
                    "platform": self._platform_label(),
                    "command_executed": (
                        "configure screen lock timeout and requirements"
                    ),
                },
            }

        if command_type == "set_wifi_policy":
            if family == "android":
                return self._fail_result(
                    "Wi-Fi policy failed",
                    "set_wifi_policy is not supported on Android; use your "
                    "Android EMM/MDM to manage Wi-Fi networks.",
                )
            if family != "windows":
                host_label = "macOS" if family == "macos" else "Linux"
                return self._fail_result(
                    "Wi-Fi policy failed",
                    f"set_wifi_policy is not supported on {host_label}; "
                    "enforced Wi-Fi allow/block policy is Windows-only",
                )
            mode = str(data.get("mode", "allowlist")).lower()
            if mode not in ("allowlist", "blocklist"):
                return self._fail_result(
                    "Wi-Fi policy failed",
                    f"mode must be 'allowlist' or 'blocklist', got '{mode}'",
                )
            networks = data.get("networks", [])
            if not isinstance(networks, list) or not networks:
                return self._fail_result(
                    "Wi-Fi policy failed", "networks must be a non-empty list"
                )
            normalized_networks: list[dict[str, object]] = []
            for net in networks:
                if isinstance(net, str):
                    normalized_networks.append(
                        {"ssid": net, "security": None, "password": None}
                    )
                elif isinstance(net, dict):
                    normalized_networks.append(
                        {
                            "ssid": str(net.get("ssid", "")),
                            "security": net.get("security"),
                            "password": net.get("password"),
                        }
                    )
            if not all(net["ssid"] for net in normalized_networks):
                return self._fail_result(
                    "Wi-Fi policy failed",
                    "each network must have a non-empty ssid",
                )
            return {
                "status": "completed",
                "result": {
                    "mode": mode,
                    "networks_configured": len(normalized_networks),
                    "profiles_removed": 0,
                    "profiles_added": sum(
                        1 for net in normalized_networks if net.get("password")
                    ),
                    "disconnected_from": None,
                    "policy_applied": True,
                    "policy_path": self._mock_policy_path("wifi_policy.json"),
                    "platform": self._platform_label(),
                    "method": "netsh",
                    "command_executed": "configure Wi-Fi allow/block list",
                },
            }

        if command_type == "notify_user":
            notify_message = data.get("message")
            if not isinstance(notify_message, str) or not notify_message.strip():
                return self._fail_result(
                    "Notification failed", "A 'message' value is required"
                )
            return {
                "status": "completed",
                "result": {
                    "message": "notification sent",
                    "command_executed": (
                        f"show notification '{str(data.get('message', ''))}'"
                    ),
                },
            }

        if command_type == "network_test":
            host = data.get("host")
            if not isinstance(host, str) or not host.strip():
                return self._fail_result(
                    "Network test failed", "A 'host' value is required"
                )
            host = host.strip()
            probe_results: dict[str, object] = {
                "dns": {"status": "pass", "address": "93.184.216.34"},
                "ping": {"status": "pass"},
            }
            port = data.get("port")
            if port is not None:
                try:
                    port = int(port)
                except (TypeError, ValueError):
                    probe_results["tcp"] = {
                        "status": "fail",
                        "error": "port must be an integer",
                    }
                else:
                    probe_results["tcp"] = {"status": "pass", "port": port}
            all_pass = all(
                isinstance(r, dict) and r.get("status") == "pass"
                for r in probe_results.values()
            )
            return {
                "status": "completed" if all_pass else "failed",
                "result": {
                    "message": f"network test for {host}",
                    "results": probe_results,
                    "command_executed": "test network connectivity to a host",
                },
            }

        if command_type == "collect_support_bundle":
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            sep = "\\" if family == "windows" else "/"
            bundle_path = f"{self._mock_temp_dir()}{sep}homepot-support-{stamp}.zip"
            return {
                "status": "completed",
                "result": {
                    "path": bundle_path,
                    "size_bytes": 184320,
                    "file_count": 8,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "command_executed": "collect a zip support bundle",
                },
            }

        if command_type == "disk_cleanup":
            target_value = data.get("target")
            target = str(target_value or self._mock_temp_dir())
            if (
                target_value is not None
                and target != self._mock_temp_dir()
                and not os.path.isdir(target)
            ):
                return self._fail_result(
                    "Disk cleanup failed", f"cleanup target not found: {target}"
                )
            return {
                "status": "completed",
                "result": {
                    "removed_files": 0,
                    "bytes_freed": 0,
                    "target": target,
                    "command_executed": "clear old temp files and caches",
                },
            }

        if command_type == "list_installed_programs":
            if family not in ("windows", "android"):
                return self._fail_result(
                    "Program listing failed",
                    "program listing is only available on Windows",
                )
            programs = self._mock_installed_programs()
            result_programs: dict[str, object] = {
                "count": len(programs),
                "programs": programs,
            }
            if family == "android":
                result_programs["scope"] = "launcher_apps"
            result_programs["command_executed"] = (
                "PackageManager launcher apps (Android)"
                if family == "android"
                else "Get-ItemProperty (Add/Remove Programs registry keys)"
            )
            return {"status": "completed", "result": result_programs}

        if command_type in (
            "install_program",
            "uninstall_program",
            "update_program",
            "upgrade_all_programs",
        ):
            if family != "windows":
                return self._fail_result(
                    "Program command failed", "winget is only available on Windows"
                )
            package = data.get("package")
            if command_type != "upgrade_all_programs":
                if not isinstance(package, str) or not package.strip():
                    return self._fail_result(
                        "Program command failed", "A 'package' value is required"
                    )
                if not all(c.isalnum() or c in "._-+" for c in package):
                    return self._fail_result(
                        "Program command failed", "Invalid package id"
                    )
            return {
                "status": "completed",
                "result": {
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "truncated": False,
                    "command_executed": self._winget_command_text(
                        command_type, package
                    ),
                },
            }

        if command_type == "bootstrap_winget":
            if family != "windows":
                return self._fail_result(
                    "winget bootstrap failed", "bootstrap_winget is Windows-only"
                )
            return {
                "status": "completed",
                "result": {
                    "exit_code": 0,
                    "stdout": "winget ready: "
                    "C:\\Program Files\\WindowsApps\\winget.exe\n",
                    "stderr": "",
                    "message": "winget (App Installer) is now available",
                    "truncated": False,
                    "command_executed": "bootstrap winget (install App Installer if missing)",
                },
            }

        if command_type == "start_program":
            if family == "android":
                android_target: str | None = None
                for key_name in ("package", "path", "program", "name", "executable"):
                    raw_target = data.get(key_name)
                    if isinstance(raw_target, str) and raw_target.strip():
                        android_target = raw_target.strip()
                        break
                if android_target is None:
                    return self._fail_result(
                        "Start program failed", "'package' is required on Android"
                    )
                if "\x00" in android_target:
                    return self._fail_result(
                        "Start program failed", "invalid Android package name"
                    )
                args = self._parse_program_args(data.get("args", data.get("arguments")))
                if args:
                    return self._fail_result(
                        "Start program failed",
                        "launch arguments are not supported for Android apps",
                    )
                resolved = self._resolve_android_app(android_target)
                if resolved is None:
                    return self._fail_result(
                        "Start program failed",
                        f"Android app not found: {android_target}",
                    )
                return {
                    "status": "completed",
                    "result": {
                        "message": "application launched",
                        "package": resolved,
                        "method": "PackageManager launch intent",
                        "command_executed": (
                            "PackageManager launch intent "
                            f"(Android package '{android_target}')"
                        ),
                    },
                }

            path_value = data.get("path")
            if not isinstance(path_value, str) or not path_value.strip():
                for key_name in ("program", "name", "executable"):
                    candidate_path = data.get(key_name)
                    if isinstance(candidate_path, str) and candidate_path.strip():
                        path_value = candidate_path
                        break
            if not isinstance(path_value, str) or not path_value.strip():
                return self._fail_result("Start program failed", "'path' is required")
            path = path_value.strip()
            if "\x00" in path:
                return self._fail_result("Start program failed", "invalid 'path'")
            args = self._parse_program_args(data.get("args", data.get("arguments")))
            working_dir = data.get("working_dir", data.get("cwd"))
            if working_dir is not None:
                if not isinstance(working_dir, str):
                    return self._fail_result(
                        "Start program failed",
                        "'working_dir' must be a string",
                    )
                working_dir = working_dir.strip() or None
                if working_dir is not None and not os.path.isdir(working_dir):
                    return self._fail_result(
                        "Start program failed",
                        "working directory does not exist: " + working_dir,
                    )
            wait = bool(data.get("wait", False))
            timeout_value = data.get("timeout_seconds", data.get("timeout"))
            if timeout_value is not None:
                try:
                    int(timeout_value)
                except (TypeError, ValueError):
                    return self._fail_result(
                        "Start program failed",
                        "timeout_seconds must be an integer",
                    )
            command_text = " ".join([path, *args]).strip() or "start_program"
            if wait:
                return {
                    "status": "completed",
                    "result": {
                        "message": "program finished",
                        "pid": 4242,
                        "path": path,
                        "returncode": 0,
                        "command_executed": command_text,
                    },
                }
            return {
                "status": "completed",
                "result": {
                    "message": "program started",
                    "pid": 4242,
                    "path": path,
                    "command_executed": command_text,
                },
            }

        if command_type == "stop_program":
            raw_target = (
                data.get("package") or data.get("name") or data.get("pid") or ""
            )
            if family == "android":
                android_stop_target: str | None = None
                for key_name in ("package", "name", "process", "program"):
                    raw_stop_target = data.get(key_name)
                    if isinstance(raw_stop_target, str) and raw_stop_target.strip():
                        android_stop_target = raw_stop_target.strip()
                        break
                if android_stop_target is None:
                    return self._fail_result(
                        "Stop program failed", "'package' is required on Android"
                    )
                if "\x00" in android_stop_target:
                    return self._fail_result(
                        "Stop program failed", "invalid Android package name"
                    )
                resolved = self._resolve_android_app(android_stop_target)
                if resolved is None:
                    return self._fail_result(
                        "Stop program failed",
                        f"Android app not found: {android_stop_target}",
                    )
                if resolved == "com.homepot.agent":
                    return self._fail_result(
                        "Stop program failed",
                        "Refusing to stop HOMEPOT Agent itself; use Restart Agent.",
                    )
                return {
                    "status": "completed",
                    "result": {
                        "message": "application suspended",
                        "package": resolved,
                        "method": "DevicePolicyManager.setPackagesSuspended",
                        "suspended": True,
                        "command_executed": (
                            "DevicePolicyManager.setPackagesSuspended "
                            f"(Android package '{raw_target}')"
                        ),
                    },
                }

            force = bool(data.get("force", False))
            command_text = f"{'kill' if force else 'terminate'} process '{raw_target}'"
            denylist = {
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
            }
            if data.get("pid") is not None:
                try:
                    pid = int(data["pid"])
                except (TypeError, ValueError):
                    return self._fail_result(
                        "Stop program failed", "'pid' must be an integer"
                    )
                if pid <= 0:
                    return self._fail_result(
                        "Stop program failed", "'pid' must be positive"
                    )
                mock_proc = next(
                    (p for p in self._mock_processes() if p.get("pid") == pid),
                    None,
                )
                if mock_proc is None:
                    return {
                        "status": "completed",
                        "result": {
                            "message": "process not running",
                            "pid": pid,
                            "killed": 0,
                            "command_executed": command_text,
                        },
                    }
                proc_name = str(mock_proc.get("name", ""))
                if proc_name.lower().removesuffix(".exe") in denylist:
                    return self._fail_result(
                        "Stop program failed",
                        "refusing to stop critical system process: " + proc_name,
                    )
                return {
                    "status": "completed",
                    "result": {
                        "message": "process stopped",
                        "pid": pid,
                        "killed": 1,
                        "command_executed": command_text,
                    },
                }

            stop_name_value = data.get("name", data.get("process", data.get("program")))
            if not isinstance(stop_name_value, str) or not stop_name_value.strip():
                return self._fail_result(
                    "Stop program failed", "'name' or 'pid' is required"
                )
            stop_name = stop_name_value.strip()
            if any(ch in stop_name for ch in ("/", "\\", "\x00")):
                return self._fail_result("Stop program failed", "invalid process name")
            target_name = stop_name.lower().removesuffix(".exe")
            if target_name in denylist:
                return self._fail_result(
                    "Stop program failed",
                    "refusing to stop critical system process: " + stop_name,
                )
            pids = [
                int(cast(Any, proc["pid"]))
                for proc in self._mock_processes()
                if str(proc.get("name", "")).lower().removesuffix(".exe") == target_name
            ]
            if not pids:
                return {
                    "status": "completed",
                    "result": {
                        "message": "no matching process",
                        "name": stop_name,
                        "killed": 0,
                        "command_executed": command_text,
                    },
                }
            return {
                "status": "completed",
                "result": {
                    "message": "process stopped",
                    "name": stop_name,
                    "killed": len(pids),
                    "pids": pids,
                    "command_executed": command_text,
                },
            }

        if command_type == "ping":
            return {
                "status": "completed",
                "result": {
                    "message": "pong",
                    "command_executed": "ping (connectivity check)",
                },
            }

        if payload is not None:
            if self._command_should_fail():
                return self._fail_result(
                    f"Command '{command_type}' execution failed",
                    "Agent reported an internal error while processing the command",
                )
            return {
                "status": "completed",
                "result": {
                    "message": f"Command '{command_type}' received and acknowledged",
                },
            }

        return {
            "status": "completed",
            "result": {
                "message": f"Unknown command '{command_type}' executed as no-op"
            },
        }

    def _command_should_fail(self) -> bool:
        return random.random() < self.config.command_failure_rate

    def _fail_result(
        self, summary: str, reason: str, details: dict[str, object] | None = None
    ) -> dict:
        result: dict[str, object] = {"error": reason, "message": reason}
        if details:
            result.update(details)
        return {"status": "failed", "result": {"summary": summary, **result}}

    def _deferred_update_terminal_result(self, command_type: str) -> dict:
        """Simulate Android's later ApkInstallReceiver terminal result."""
        version = MOCK_APP_VERSION
        if self._command_should_fail():
            detail = "Install failed (status 1: INSTALL_FAILED_INVALID_APK)"
            return {
                "status": "failed",
                "result": {"message": detail, "version": version},
            }
        label = (
            "Rollback installed"
            if command_type == "rollback_app"
            else "Update installed"
        )
        return {
            "status": "completed",
            "result": {"message": f"{label} {version}", "version": version},
        }

    async def _wait_or_shutdown(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._shutdown_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    # --
    # Lifecycle
    # --

    async def start(self) -> None:
        print(f"\n{'=' * 60}")
        print(f"  {self._banner}")
        print(f"  Device:  {self.config.device_name}")
        print(f"  Backend: {self.config.backend_url}")
        print(
            f"  Mock DNA: hostname={self.config.mock_hostname}"
            f", MAC={self.config.mock_mac}, IP={self.config.mock_ip}"
        )
        print(f"{'=' * 60}\n")

        self._http = httpx.AsyncClient(timeout=30.0)
        try:
            if not self._try_restore():
                await self._provision()
            else:
                await self._register_dna()

            await self._apply_default_consent()

            print(f"\n  Device ID: {self.device_id}")
            print(f"  Site ID:   {self.config.site_id}")
            if self._push_channel:
                print(
                    f"  Push:      channel={self._push_channel}"
                    f", token={self._push_token}"
                )
            print(
                "\n  Starting loops"
                f" (heartbeat={self.config.heartbeat_interval}s"
                f", telemetry={self.config.telemetry_interval}s"
                f", commands={self.config.command_poll_interval}s"
                f", pushes={self.config.push_poll_interval}s"
                f", logs={self.config.logs_interval}s"
                f", audits={self.config.audit_interval}s"
                f", jobs={self.config.jobs_interval}s"
                f", alerts={self.config.alerts_interval}s"
                f", permissions={self.config.permission_sync_interval}s)"
            )
            print("  Press Ctrl+C to stop.\n")

            await asyncio.gather(
                self._heartbeat_loop(),
                self._telemetry_loop(),
                self._command_poll_loop(),
                self._push_loop(),
                self._logs_loop(),
                self._audit_loop(),
                self._jobs_loop(),
                self._alerts_loop(),
                self._consent_loop(),
            )
        finally:
            await self._send_final_offline_heartbeat()
            await self._http.aclose()

    def stop(self) -> None:
        self._shutdown_event.set()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(
    argv: list[str] | None = None, defaults: dict | None = None
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HOMEPOT POS Device Emulator")
    d = defaults or {}
    parser.add_argument("--config", "-c", type=str, help="Path to JSON config file")
    parser.add_argument("--backend-url", type=str, default=None, help="Backend URL")
    parser.add_argument(
        "--site-id", type=str, default="", help="Site ID to provision under"
    )
    parser.add_argument(
        "--bootstrap-key", type=str, default="", help="Bootstrap key for provisioning"
    )
    parser.add_argument(
        "--device-name",
        type=str,
        default=d.get("device_name", "linux-pos-emulator-1"),
        help="Device name",
    )
    parser.add_argument(
        "--os-details",
        type=str,
        default=None,
        help="Operating system label (e.g. 'Linux 6.8.0 (Debian 12)', 'Android 14')",
    )
    parser.add_argument(
        "--device-type",
        type=str,
        default=None,
        help="Device type/category (e.g. 'pos_terminal', 'tablet')",
    )
    parser.add_argument(
        "--mock-mac",
        type=str,
        default=d.get("mock_mac", "02:42:ac:11:00:02"),
        help="Mock MAC address",
    )
    parser.add_argument(
        "--mock-ip",
        type=str,
        default=d.get("mock_ip", "192.168.1.100"),
        help="Mock local IP",
    )
    parser.add_argument(
        "--mock-hostname",
        type=str,
        default=d.get("mock_hostname", "linux-pos-001"),
        help="Mock hostname",
    )
    parser.add_argument(
        "--mock-firmware",
        type=str,
        default=d.get("mock_firmware", "2.4.1"),
        help="Mock firmware version",
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=10.0,
        help="Heartbeat interval (seconds)",
    )
    parser.add_argument(
        "--telemetry-interval",
        type=float,
        default=15.0,
        help="Telemetry interval (seconds)",
    )
    parser.add_argument(
        "--command-poll-interval",
        type=float,
        default=15.0,
        help="Command poll interval (seconds)",
    )
    parser.add_argument(
        "--push-poll-interval",
        type=float,
        default=15.0,
        help="Push notification poll interval (seconds)",
    )
    parser.add_argument(
        "--logs-interval",
        type=float,
        default=15.0,
        help="Live-log report interval (seconds)",
    )
    parser.add_argument(
        "--audit-interval",
        type=float,
        default=60.0,
        help="Audit event report interval (seconds)",
    )
    parser.add_argument(
        "--jobs-interval",
        type=float,
        default=30.0,
        help="Job history report interval (seconds)",
    )
    parser.add_argument(
        "--alerts-interval",
        type=float,
        default=90.0,
        help="Alert injection report interval (seconds)",
    )
    parser.add_argument(
        "--command-failure-rate",
        type=float,
        default=0.1,
        help="Probability (0..1) a pushed command fails on the device",
    )
    parser.add_argument(
        "--permission-consent-mode",
        type=str,
        default=None,
        choices=PERMISSION_CONSENT_MODES,
        help=(
            "How the device's owner consents to permissions: auto (mostly grant, "
            "occasionally deny, and toggles over time), fixed (grant all supported "
            "at boot and keep), or deny (refuse everything)"
        ),
    )
    parser.add_argument(
        "--permission-sync-interval",
        type=float,
        default=None,
        help="Seconds between device-initiated consent syncs",
    )
    return parser.parse_args(argv)


def build_config(
    args: argparse.Namespace, defaults: dict | None = None
) -> EmulatorConfig:
    d = defaults or {}
    if args.config:
        path = Path(args.config)
        if not path.exists():
            print(f"Config file not found: {path}", file=sys.stderr)
            sys.exit(1)
        with open(path) as f:
            cfg = json.load(f)
        config = EmulatorConfig.from_dict({**d, **cfg})
        if args.backend_url:
            config.backend_url = args.backend_url
        if args.os_details:
            config.os_details = args.os_details
        if args.device_type:
            config.device_type = args.device_type
        if args.site_id:
            config.site_id = args.site_id
        if args.bootstrap_key:
            config.bootstrap_key = args.bootstrap_key
        if args.permission_consent_mode:
            config.permission_consent_mode = args.permission_consent_mode
        if args.permission_sync_interval:
            config.permission_sync_interval = args.permission_sync_interval
        return config

    return EmulatorConfig(
        backend_url=args.backend_url or DEFAULT_BACKEND_URL,
        site_id=args.site_id,
        bootstrap_key=args.bootstrap_key,
        device_name=args.device_name.strip(),
        os_details=args.os_details or d.get("os_details", "Linux 6.8.0 (Debian 12)"),
        device_type=args.device_type or d.get("device_type", "pos_terminal"),
        mock_mac=args.mock_mac,
        mock_ip=args.mock_ip,
        mock_hostname=args.mock_hostname,
        mock_firmware=args.mock_firmware,
        heartbeat_interval=args.heartbeat_interval,
        telemetry_interval=args.telemetry_interval,
        command_poll_interval=args.command_poll_interval,
        push_poll_interval=args.push_poll_interval,
        logs_interval=args.logs_interval,
        audit_interval=args.audit_interval,
        jobs_interval=args.jobs_interval,
        alerts_interval=args.alerts_interval,
        command_failure_rate=args.command_failure_rate,
        permission_consent_mode=args.permission_consent_mode or "auto",
        permission_sync_interval=args.permission_sync_interval or 20.0,
    )


def main(
    argv: list[str] | None = None,
    defaults: dict | None = None,
    emulator_class: type[POSEmulator] = POSEmulator,
    banner: str = "HOMEPOT POS Emulator",
) -> None:
    args = parse_args(argv, defaults)
    config = build_config(args, defaults)

    if not config.site_id or not config.bootstrap_key:
        print("Error: --site-id and --bootstrap-key are required", file=sys.stderr)
        print(
            "  Either pass them on the CLI or provide a --config file.", file=sys.stderr
        )
        sys.exit(1)

    emulator = emulator_class(config, banner=banner)

    def _signal_handler() -> None:
        print("\n  Shutting down ...")
        emulator.stop()

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, _signal_handler)

    print(
        f"\n  Started at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        f" (PID {os.getpid()})"
    )

    try:
        loop.run_until_complete(emulator.start())
    except KeyboardInterrupt:
        pass
    finally:
        print(
            f"  Emulator stopped at "
            f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (PID {os.getpid()})"
        )
        loop.close()


if __name__ == "__main__":
    main()
