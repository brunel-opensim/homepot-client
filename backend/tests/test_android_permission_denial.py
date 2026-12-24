"""Explicit Android capability and permission-denial tests.

Covers the three layers that keep Android devices from receiving root-gated
commands:

- Canonical capability derivation for Android (``root_access: False``).
- Backend permission endpoint rejection (HTTP 422) for unsupported grants and
  acceptance of the supported Android permission set.
- Agent-side gating denying root-gated commands for the Android permission
  set while allowed commands still execute.
"""

import asyncio
import os
import tempfile
from typing import Any, Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from homepot.agent.utils.command_poller import (
    REQUIRED_PERMISSION,
    _check_permission,
    process_command,
    required_permissions_for_command,
)
from homepot.app.api.API_v1.Endpoints.DevicePermissionsEndpoint import (
    _get_capabilities_dict,
)
from homepot.app.api.API_v1.Endpoints.DevicesEndpoints import _device_capabilities_view
from homepot.app.auth_utils import hash_password
from homepot.app.main import app
from homepot.app.schemas.os_capabilities import (
    ALL_PERMISSION_KEYS,
    derive_capabilities,
    derive_push_channel,
    resolve_capabilities,
)
from homepot.config import reload_settings
import homepot.database
from homepot.models import Base, Device, LifecycleState, Site

ANDROID_PERMISSIONS: dict[str, bool] = {
    "root_access": False,
    "manage_access": True,
    "command_execution": True,
    "process_monitoring": True,
    "filesystem_access": True,
    "network_monitoring": True,
}

ANDROID_MANAGE_COMMANDS = [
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
]

ANDROID_UNSUPPORTED_ROOT_COMMANDS = [
    "shutdown",
    "run_command",
    "run_script",
    "scan_filesystem",
    "install_program",
    "uninstall_program",
    "update_program",
    "upgrade_all_programs",
    "restart_service",
    "set_service_state",
    "set_wifi_policy",
    "bootstrap_winget",
]

ROOT_GATED_COMMANDS = ANDROID_MANAGE_COMMANDS + ANDROID_UNSUPPORTED_ROOT_COMMANDS

ALLOWED_COMMANDS = [
    "health_check",
    "list_processes",
    "list_connections",
    "list_drives",
    "get_system_info",
    "get_battery_status",
    "set_battery_alert",
    "network_test",
    "notify_user",
    "lock_screen",
    "tail_system_log",
    "list_sessions",
    "collect_support_bundle",
    "disk_cleanup",
    "list_installed_programs",
]


@pytest.fixture
def file_db(monkeypatch: Any) -> Generator[None, None, None]:
    """Use a temp file-based SQLite DB so sync and async engines share data."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    db_url = f"sqlite:///{path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DATABASE__URL", db_url)
    reload_settings()

    if homepot.database._db_service is not None:
        try:
            asyncio.run(homepot.database._db_service.close())
        except Exception:
            pass
        homepot.database._db_service = None

    new_engine = create_engine(
        db_url, connect_args={"check_same_thread": False}, pool_pre_ping=True
    )
    Base.metadata.create_all(bind=new_engine)
    new_session_local = sessionmaker(bind=new_engine, autocommit=False, autoflush=False)
    monkeypatch.setattr(homepot.database, "sync_engine", new_engine)
    monkeypatch.setattr(homepot.database, "SessionLocal", new_session_local)

    yield

    new_engine.dispose()
    if os.path.exists(path):
        try:
            os.unlink(path)
        except OSError:
            pass


def _seed_android_device(
    device_id: str = "android-pos-1",
    os_details: str = "Android 14",
    api_key: str = "android-api-key",
) -> tuple[str, str]:
    """Seed an active Android device and return its id and API key."""
    db = homepot.database.SessionLocal()
    try:
        site = Site(
            site_id="site-android-permissions",
            name="Android Permissions Site",
            location="Lab",
        )
        db.add(site)
        db.commit()
        db.refresh(site)

        device = Device(
            device_id=device_id,
            name="Android POS",
            device_type="pos_terminal",
            site_id=site.id,
            api_key_hash=hash_password(api_key),
            is_active=True,
            lifecycle_state=LifecycleState.ACTIVE.value,
            os_details=os_details,
        )
        db.add(device)
        db.commit()
    finally:
        db.close()
    return device_id, api_key


def _device_headers(device_id: str, api_key: str) -> dict[str, str]:
    return {"X-Device-ID": device_id, "X-API-Key": api_key}


def test_android_capability_map_disables_root_only() -> None:
    """Android supports non-root management but not root access."""
    capabilities = derive_capabilities("Android 14")
    assert capabilities["root_access"] is False
    assert capabilities["manage_access"] is True
    for key in ALL_PERMISSION_KEYS:
        if key != "root_access":
            assert capabilities[key] is True
    assert derive_push_channel("Android 14") == "fcm"


def test_desktop_capabilities_keep_root_and_disable_manage_access() -> None:
    """Desktop OSes keep root_access and do not expose Android manage_access."""
    for os_details in ("Linux 6.8.0 (Debian 12)", "macOS 14", "Windows 11"):
        capabilities = derive_capabilities(os_details)
        assert capabilities["root_access"] is True
        assert capabilities["manage_access"] is False


def test_android_capabilities_override_stale_stored_map() -> None:
    """Stored legacy capabilities cannot keep root_access or hide manage_access."""
    stale = {
        "root_access": True,
        "manage_access": False,
        "command_execution": True,
        "process_monitoring": True,
        "filesystem_access": True,
        "network_monitoring": True,
    }
    device = Device(
        device_id="android-stale-caps",
        name="Android stale caps",
        device_type="pos_terminal",
        site_id=1,
        os_details="Android 17",
        capabilities=stale,
    )

    for capabilities in (
        resolve_capabilities("Android 17", stale),
        _get_capabilities_dict(device),
        _device_capabilities_view(device),
    ):
        assert capabilities["root_access"] is False
        assert capabilities["manage_access"] is True

    # Unknown OS strings still fall back to stored capabilities.
    fallback_device = Device(
        device_id="unknown-os-caps",
        name="Unknown OS",
        device_type="other",
        site_id=1,
        os_details="UnknownOS 1",
        capabilities=stale,
    )
    fallback_caps = _device_capabilities_view(fallback_device)
    assert fallback_caps["root_access"] is True
    assert fallback_caps["manage_access"] is False


def test_device_permissions_endpoint_rejects_root_grant_on_android(
    file_db: None,
) -> None:
    """Requesting root_access for an Android device returns 422."""
    device_id, api_key = _seed_android_device()
    client = TestClient(app)

    response = client.patch(
        f"/api/v1/devices/device/{device_id}/permissions",
        json={"permissions": {"root_access": True}},
        headers=_device_headers(device_id, api_key),
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Permission 'root_access' is not supported by this device's OS"
    )


def test_device_permissions_endpoint_allows_supported_android_grants(
    file_db: None,
) -> None:
    """Supported Android grants are accepted while root_access stays denied."""
    device_id, api_key = _seed_android_device()
    client = TestClient(app)
    headers = _device_headers(device_id, api_key)

    response = client.patch(
        f"/api/v1/devices/device/{device_id}/permissions",
        json={
            "permissions": {
                "manage_access": True,
                "command_execution": True,
                "process_monitoring": True,
                "filesystem_access": True,
                "network_monitoring": True,
            }
        },
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["capabilities"]["root_access"] is False
    assert data["capabilities"]["manage_access"] is True
    assert data["permissions"]["root_access"] is False
    assert data["permissions"]["manage_access"] is True
    for key in (
        "command_execution",
        "process_monitoring",
        "filesystem_access",
        "network_monitoring",
    ):
        assert data["permissions"][key] is True

    read_response = client.get(
        f"/api/v1/devices/device/{device_id}/permissions", headers=headers
    )
    assert read_response.status_code == 200
    assert read_response.json()["data"]["capabilities"]["root_access"] is False

    denied = client.patch(
        f"/api/v1/devices/device/{device_id}/permissions",
        json={"permissions": {"root_access": True}},
        headers=headers,
    )
    assert denied.status_code == 422


def test_android_manage_grant_visible_on_device_record(file_db: None) -> None:
    """Dashboard device read exposes granted manage_access and no root capability."""
    device_id, api_key = _seed_android_device(device_id="android-manage-record-1")
    client = TestClient(app)
    headers = _device_headers(device_id, api_key)

    patch = client.patch(
        f"/api/v1/devices/device/{device_id}/permissions",
        json={"permissions": {"manage_access": True}},
        headers=headers,
    )
    assert patch.status_code == 200

    record = client.get(f"/api/v1/devices/device/{device_id}", headers=headers)
    assert record.status_code == 200
    body = record.json()
    assert body["device_permissions"]["manage_access"] is True
    assert body["capabilities"]["root_access"] is False
    assert body["capabilities"]["manage_access"] is True


def test_agent_denies_all_root_gated_commands_for_android_permissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Desktop root-gated commands are denied for a non-root permission set."""
    assert set(ROOT_GATED_COMMANDS).issubset(REQUIRED_PERMISSION)

    # Evaluate permission gating on a desktop OS where every root-gated
    # command is OS-supported, independent of the test runner's host OS.
    monkeypatch.setattr(
        "homepot.agent.utils.command_poller._current_os_family",
        lambda: "windows",
    )
    for command_type in ROOT_GATED_COMMANDS:
        assert required_permissions_for_command(command_type) == ["root_access"]
        denial = _check_permission(command_type, ANDROID_PERMISSIONS)
        assert denial is not None
        assert denial == (
            f"Permission denied: root_access not granted for '{command_type}'"
        )


def test_android_manage_commands_require_manage_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Android Manage-tier commands use manage_access, not root_access."""
    monkeypatch.setattr("homepot.agent.utils.command_poller.is_android", lambda: True)
    for command_type in ANDROID_MANAGE_COMMANDS:
        assert required_permissions_for_command(
            command_type, is_android_device=True
        ) == ["manage_access"]
        assert _check_permission(command_type, ANDROID_PERMISSIONS) is None
        denial = _check_permission(
            command_type, {**ANDROID_PERMISSIONS, "manage_access": False}
        )
        assert denial == (
            f"Permission denied: manage_access not granted for '{command_type}'"
        )


def test_android_unsupported_commands_report_os_support_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Commands Android cannot perform fail with an explicit OS-support error."""
    monkeypatch.setattr("homepot.agent.utils.command_poller.is_android", lambda: True)
    for command_type in ANDROID_UNSUPPORTED_ROOT_COMMANDS:
        assert required_permissions_for_command(
            command_type, is_android_device=True
        ) == ["root_access"]
        denial = _check_permission(command_type, ANDROID_PERMISSIONS)
        assert denial is not None
        assert "not supported on Android" in denial
        assert command_type in denial
        assert "Permission denied" not in denial


def test_agent_process_command_rejects_unsupported_root_commands_on_android(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OS-unsupported commands fail cleanly on Android before touching the host."""
    monkeypatch.setattr("homepot.agent.utils.command_poller.is_android", lambda: True)
    for command_type, payload in (
        (
            "run_command",
            {"data": {"command": "echo should-not-run"}},
        ),
        ("shutdown", {}),
        ("scan_filesystem", {"data": {"path": "/"}}),
        ("install_program", {"data": {"package_id": "example"}}),
        ("set_wifi_policy", {"data": {"mode": "blocklist", "networks": ["x"]}}),
    ):
        result = process_command(
            {
                "command_id": f"cmd-{command_type}",
                "command_type": command_type,
                "payload": payload,
            },
            ANDROID_PERMISSIONS,
        )
        assert result["status"] == "failed"
        assert "not supported on Android" in result["result"]["error"]


def test_agent_allows_non_root_commands_for_android_permissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The non-root permission set permits all non-root gated commands."""
    # Evaluate permission gating on Windows where the allowed monitor set is
    # OS-supported, independent of the test runner's host OS.
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(
            "homepot.agent.utils.command_poller._current_os_family",
            lambda: "windows",
        )
        for command_type in ALLOWED_COMMANDS:
            assert required_permissions_for_command(command_type) != ["root_access"]
            assert _check_permission(command_type, ANDROID_PERMISSIONS) is None

    ping = process_command(
        {"command_id": "cmd-ping", "command_type": "ping"}, ANDROID_PERMISSIONS
    )
    assert ping["status"] == "completed"

    system_info = process_command(
        {"command_id": "cmd-info", "command_type": "get_system_info"},
        ANDROID_PERMISSIONS,
    )
    assert system_info["status"] == "completed"
    assert system_info["result"]["os"]

    processes = process_command(
        {"command_id": "cmd-procs", "command_type": "list_processes"},
        ANDROID_PERMISSIONS,
    )
    assert processes["status"] in {"completed", "failed"}
    assert (
        "error" not in processes.get("result", {})
        or "permission" not in str(processes["result"]["error"]).lower()
    )
