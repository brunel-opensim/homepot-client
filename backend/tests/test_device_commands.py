"""Tests for device command management."""

import asyncio
from datetime import datetime, timedelta, timezone
import os
import secrets
import tempfile
from typing import Any, Dict, Generator
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from homepot.app.auth_utils import create_access_token, hash_password
from homepot.config import reload_settings
import homepot.database
from homepot.models import (
    Base,
    CommandStatus,
    Device,
    DeviceCommand,
    EnrolmentIntent,
    EnrolmentIntentStatus,
    LifecycleState,
    Site,
    User,
)


@pytest.fixture(autouse=True)
def mock_db_url(monkeypatch):
    """Use a temporary database for these tests to avoid file locking issues."""
    # Create a temp file
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)

    # Set env var
    db_url = f"sqlite:///{path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DATABASE__URL", db_url)

    # Reload settings to pick up new env var
    reload_settings()

    # Reset the database service singleton so it picks up the new settings
    if homepot.database._db_service is not None:
        try:
            # Properly close the previous async engine to clean up threads/loops
            asyncio.run(homepot.database._db_service.close())
        except Exception:
            # If loop is already closed or other error, just proceed
            pass
        homepot.database._db_service = None

    # Create new sync engine for the temp DB (for create_all)
    new_engine = create_engine(
        db_url, connect_args={"check_same_thread": False}, pool_pre_ping=True
    )

    # Create tables
    Base.metadata.create_all(bind=new_engine)

    # Create new sessionmaker
    NewSessionLocal = sessionmaker(bind=new_engine, autocommit=False, autoflush=False)

    # Patch the database module globals
    monkeypatch.setattr(homepot.database, "sync_engine", new_engine)
    monkeypatch.setattr(homepot.database, "SessionLocal", NewSessionLocal)

    yield

    # Cleanup
    new_engine.dispose()
    if os.path.exists(path):
        try:
            os.unlink(path)
        except OSError:
            pass


@pytest.fixture(autouse=True)
def reset_rate_limiter() -> Generator[None, None, None]:
    """Keep per-test command requests from exhausting the shared limiter."""
    from homepot.app.utils.limiter import limiter

    limiter.reset()
    yield
    limiter.reset()


# Use the client fixture from conftest.py
def test_device_command_flow(client: TestClient):
    """Test the full flow of device management.

    1. Create Site (as admin)
    2. Create Device (in DB, get API Key)
    3. Queue Command (as admin)
    4. Retrieve Pending Commands (as Device)
    """
    # Create admin user for auth
    db = homepot.database.SessionLocal()
    try:
        admin = User(
            email="admin@cmd.test",
            username="admin_cmd",
            hashed_password=hash_password("pass"),
            is_admin=True,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(admin)
        db.commit()
        db.refresh(admin)
    finally:
        db.close()

    token = create_access_token({"sub": "admin@cmd.test"})
    auth_headers = {"Authorization": f"Bearer {token}"}

    # 1. Create Site
    site_id = "test-site-cmd-flow"
    site_data = {
        "site_id": site_id,
        "name": "Command Flow Test Site",
        "location": "Test Lab",
    }
    response = client.post("/api/v1/sites/", json=site_data, headers=auth_headers)
    if response.status_code != 409:
        assert response.status_code == 200
    site_id = response.json()["site_id"]

    # 2. Create Device directly in DB
    device_id = "test-device-cmd-flow"
    api_key = secrets.token_urlsafe(32)
    api_key_hash = hash_password(api_key)

    db = homepot.database.SessionLocal()
    try:
        site = db.query(Site).filter(Site.site_id == site_id).first()
        assert site is not None, "Site must exist"
        device = Device(
            device_id=device_id,
            name="Command Flow Device",
            device_type="pos_terminal",
            site_id=site.id,
            api_key_hash=api_key_hash,
            is_active=True,
            lifecycle_state=LifecycleState.ACTIVE.value,
        )
        db.add(device)
        db.commit()
    finally:
        db.close()

    # 3. Queue Command (as authenticated admin)
    command_payload = {
        "command_type": "ping",
        "payload": {"reason": "integration_test"},
    }
    response = client.post(
        f"/api/v1/devices/{device_id}/commands",
        json=command_payload,
        headers=auth_headers,
    )
    assert response.status_code == 201
    cmd_data = response.json()
    command_id = cmd_data["command_id"]
    assert cmd_data["status"] == "pending"

    # 4. Get Pending Commands (As Device)
    device_headers = {"X-Device-ID": device_id, "X-API-Key": api_key}
    response = client.get("/api/v1/devices/pending", headers=device_headers)
    assert response.status_code == 200
    pending_cmds = response.json()

    # Verify our command is in the list
    found = False
    for cmd in pending_cmds:
        if cmd["command_id"] == command_id:
            found = True
            assert cmd["command_type"] == "ping"
            break
    assert found, "Queued command not found in pending list"


def test_device_auth_failure(client: TestClient):
    """Test that invalid credentials are rejected."""
    headers = {"X-Device-ID": "non-existent-device", "X-API-Key": "invalid-key"}
    response = client.get("/api/v1/devices/pending", headers=headers)
    assert response.status_code == 401


def test_command_queuing_blocked_while_suspended(client: TestClient):
    """Commands must not be queueable for a suspended device.

    A suspended device is server-side isolated (its polls get 403), so a queued
    command would sit unseen and then be delivered the moment the device is
    resumed, without re-authorisation at execution time.
    """
    db = homepot.database.SessionLocal()
    try:
        admin = User(
            email="admin@cmd-suspend.test",
            username="admin_cmd_suspend",
            hashed_password=hash_password("pass"),
            is_admin=True,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(admin)
        db.commit()
    finally:
        db.close()

    token = create_access_token({"sub": "admin@cmd-suspend.test"})
    auth_headers = {"Authorization": f"Bearer {token}"}

    site_id = "test-site-cmd-suspend"
    response = client.post(
        "/api/v1/sites/",
        json={"site_id": site_id, "name": "Suspend Gate Site", "location": "Lab"},
        headers=auth_headers,
    )
    if response.status_code != 409:
        assert response.status_code == 200
    site_id = response.json()["site_id"]

    db = homepot.database.SessionLocal()
    try:
        site = db.query(Site).filter(Site.site_id == site_id).first()
        assert site is not None
        device_id = "dev-cmd-suspended"
        device = Device(
            device_id=device_id,
            name="Suspended Device",
            device_type="pos_terminal",
            site_id=site.id,
            api_key_hash=hash_password("irrelevant"),
            is_active=False,
            lifecycle_state=LifecycleState.SUSPENDED.value,
        )
        db.add(device)
        db.commit()
    finally:
        db.close()

    response = client.post(
        f"/api/v1/devices/{device_id}/commands",
        json={"command_type": "ping", "payload": {"reason": "should be blocked"}},
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert "can only be queued for 'active' devices" in response.json()["detail"]


# -- Helpers for command history tests --

TEST_ADMIN_EMAIL = "admin.history@test.local"


def _setup_site_and_device(client: TestClient) -> Dict[str, Any]:
    """Create a site and device, returning IDs and auth headers."""
    db = homepot.database.SessionLocal()
    try:
        existing = db.query(User).filter(User.email == TEST_ADMIN_EMAIL).first()
        if not existing:
            admin = User(
                email=TEST_ADMIN_EMAIL,
                username="admin_history",
                hashed_password=hash_password("pass"),
                is_admin=True,
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
            db.add(admin)
            db.commit()
    finally:
        db.close()

    token = create_access_token({"sub": TEST_ADMIN_EMAIL})
    auth_headers = {"Authorization": f"Bearer {token}"}

    site_id = "test-site-history"
    resp = client.post(
        "/api/v1/sites",
        json={
            "site_id": site_id,
            "name": "History Test Site",
        },
        headers=auth_headers,
    )
    if resp.status_code not in (200, 409):
        assert False, f"Failed to create site: {resp.text}"
    site_id = resp.json()["site_id"]

    device_id = "test-device-history"
    api_key = secrets.token_urlsafe(32)
    api_key_hash = hash_password(api_key)

    db = homepot.database.SessionLocal()
    try:
        site = db.query(Site).filter(Site.site_id == site_id).first()
        assert site is not None
        existing_dev = db.query(Device).filter(Device.device_id == device_id).first()
        if not existing_dev:
            device = Device(
                device_id=device_id,
                name="History Device",
                device_type="pos_terminal",
                site_id=site.id,
                api_key_hash=api_key_hash,
                is_active=True,
                lifecycle_state=LifecycleState.ACTIVE.value,
            )
            db.add(device)
            db.commit()
            db.refresh(device)
    finally:
        db.close()

    return {
        "site_id": site_id,
        "device_id": device_id,
        "api_key": api_key,
        "auth_headers": auth_headers,
    }


def _queue_command(
    client: TestClient,
    device_id: str,
    headers: Dict[str, str],
    command_type: str = "ping",
) -> str:
    """Queue a command and return its command_id."""
    resp = client.post(
        f"/api/v1/devices/{device_id}/commands",
        json={"command_type": command_type, "payload": {"test": True}},
        headers=headers,
    )
    assert resp.status_code == 201, f"Failed to queue command: {resp.text}"
    return resp.json()["command_id"]


def _set_permissions(device_id: str, permissions: Dict[str, bool]) -> None:
    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter(Device.device_id == device_id).first()
        assert device is not None
        device.device_permissions = permissions
        db.commit()
    finally:
        db.close()


def _set_device_os(device_id: str, os_details: str | None) -> None:
    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter(Device.device_id == device_id).first()
        assert device is not None
        device.os_details = os_details
        db.commit()
    finally:
        db.close()


@pytest.mark.parametrize(
    ("os_details", "command_type", "expected_family", "expected_supported"),
    [
        ("Ubuntu 24.04", "bootstrap_winget", "linux", ["windows"]),
        ("macOS 14", "install_program", "macos", ["windows"]),
        (
            "Android 14",
            "tail_system_log",
            "android",
            ["linux", "macos", "windows"],
        ),
        (
            "Android 14",
            "run_script",
            "android",
            ["linux", "macos", "windows"],
        ),
        ("Linux 6.8", "set_wifi_policy", "linux", ["windows"]),
        ("macOS 14", "set_wifi_policy", "macos", ["windows"]),
    ],
)
def test_queue_command_rejects_command_unsupported_on_device_os(
    client: TestClient,
    os_details: str,
    command_type: str,
    expected_family: str,
    expected_supported: list[str],
) -> None:
    """The queue endpoint rejects command/OS mismatches before creating a row."""
    ctx = _setup_site_and_device(client)
    _set_device_os(ctx["device_id"], os_details)
    _set_permissions(
        ctx["device_id"],
        {"root_access": True, "manage_access": True},
    )

    response = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands",
        json={"command_type": command_type, "payload": {"data": {}}},
        headers=ctx["auth_headers"],
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "command_not_supported_on_os"
    assert detail["command_type"] == command_type
    assert detail["os_family"] == expected_family
    assert detail["supported_os"] == expected_supported
    assert "not supported on" in detail["message"]

    history = client.get(
        f"/api/v1/devices/device/{ctx['device_id']}/commands",
        headers=ctx["auth_headers"],
    )
    assert history.status_code == 200
    assert history.json() == []


def test_queue_command_rejects_unrecognised_device_os(client: TestClient) -> None:
    """An explicit but unrecognised OS fails closed at queue time."""
    ctx = _setup_site_and_device(client)
    _set_device_os(ctx["device_id"], "TestOS 1.0")
    _set_permissions(ctx["device_id"], {"root_access": True})

    response = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands",
        json={"command_type": "ping", "payload": {}},
        headers=ctx["auth_headers"],
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "command_not_supported_on_os"
    assert detail["os_family"] is None
    assert "TestOS 1.0" in detail["message"]
    assert detail["supported_os"] == ["android", "linux", "macos", "windows"]


@pytest.mark.parametrize(
    ("os_details", "command_type", "permissions"),
    [
        ("Windows 11", "install_program", {"root_access": True}),
        ("Ubuntu 24.04", "run_command", {"root_access": True}),
        ("macOS 14", "restart_service", {"root_access": True}),
        ("Android 14", "update_app", {"manage_access": True}),
        ("Android 14", "collect_support_bundle", {"command_execution": True}),
    ],
)
def test_queue_command_accepts_command_supported_on_device_os(
    client: TestClient,
    os_details: str,
    command_type: str,
    permissions: Dict[str, bool],
) -> None:
    """Supported command/OS pairs continue to queue normally."""
    ctx = _setup_site_and_device(client)
    _set_device_os(ctx["device_id"], os_details)
    _set_permissions(ctx["device_id"], permissions)

    response = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands",
        json={"command_type": command_type, "payload": {"data": {}}},
        headers=ctx["auth_headers"],
    )

    assert response.status_code == 201, response.text
    assert response.json()["command_type"] == command_type


@pytest.mark.parametrize(
    ("os_details", "command_type", "payload", "expected_family", "expected_preview"),
    [
        (
            "Windows 11",
            "restart",
            {"data": {}},
            "windows",
            "shutdown /r /t 0",
        ),
        (
            "Ubuntu 24.04",
            "restart",
            {"data": {}},
            "linux",
            "shutdown -r now",
        ),
        (
            "macOS 14",
            "restart_service",
            {"data": {"service_name": "Spooler"}},
            "macos",
            "launchctl kickstart -k 'system/Spooler'",
        ),
        (
            "Android 14",
            "restart",
            {"data": {}},
            "android",
            "DevicePolicyManager.reboot() (Android device owner)",
        ),
    ],
)
def test_preview_command_returns_generated_os_command_without_queueing(
    client: TestClient,
    os_details: str,
    command_type: str,
    payload: Dict[str, Any],
    expected_family: str,
    expected_preview: str,
) -> None:
    """Preview reports the target-OS command and never queues a command."""
    ctx = _setup_site_and_device(client)
    _set_device_os(ctx["device_id"], os_details)
    # No permissions granted: preview still works while queueing would 403.
    _set_permissions(ctx["device_id"], {})

    response = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands/preview",
        json={"command_type": command_type, "payload": payload},
        headers=ctx["auth_headers"],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["command_type"] == command_type
    assert body["os_family"] == expected_family
    assert body["command_preview"] == expected_preview
    assert _history_for(client, ctx) == []


def test_preview_command_rejects_unsupported_os_and_unknown_command(
    client: TestClient,
) -> None:
    """Preview shares the queue endpoint's OS and command-type validation."""
    ctx = _setup_site_and_device(client)
    _set_device_os(ctx["device_id"], "Ubuntu 24.04")

    unsupported = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands/preview",
        json={"command_type": "install_program", "payload": {"data": {}}},
        headers=ctx["auth_headers"],
    )
    assert unsupported.status_code == 422
    assert unsupported.json()["detail"]["code"] == "command_not_supported_on_os"

    unknown = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands/preview",
        json={"command_type": "not_a_command", "payload": {}},
        headers=ctx["auth_headers"],
    )
    assert unknown.status_code == 422
    assert "Unsupported command type" in unknown.json()["detail"]


def test_run_command_requires_root_grant(client: TestClient) -> None:
    """The API rejects command execution before the owner grants root."""
    ctx = _setup_site_and_device(client)
    _set_permissions(ctx["device_id"], {"root_access": False})

    resp = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands",
        json={
            "command_type": "run_command",
            "payload": {"data": {"command": "whoami"}},
        },
        headers=ctx["auth_headers"],
    )

    assert resp.status_code == 403
    assert resp.json()["detail"]["missing_permissions"] == ["root_access"]


def test_manage_grant_alone_denies_run_command(client: TestClient) -> None:
    """A manage (command_execution) grant alone cannot run commands — root needed."""
    ctx = _setup_site_and_device(client)
    _set_permissions(ctx["device_id"], {"command_execution": True})

    resp = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands",
        json={
            "command_type": "run_command",
            "payload": {"data": {"command": "whoami"}},
        },
        headers=ctx["auth_headers"],
    )

    assert resp.status_code == 403
    assert resp.json()["detail"]["missing_permissions"] == ["root_access"]


def test_run_command_queues_after_root_grant(client: TestClient) -> None:
    """The API queues commands after the owner grants root access."""
    ctx = _setup_site_and_device(client)
    _set_permissions(ctx["device_id"], {"root_access": True})

    resp = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands",
        json={
            "command_type": "run_command",
            "payload": {"data": {"command": "whoami"}},
        },
        headers=ctx["auth_headers"],
    )

    assert resp.status_code == 201
    assert resp.json()["command_type"] == "run_command"


def test_unprivileged_shell_requires_manage_grant(client: TestClient) -> None:
    """Free-form shell commands are Manage-gated on desktop and Android."""
    ctx = _setup_site_and_device(client)
    _set_device_os(ctx["device_id"], "Windows 11")
    _set_permissions(ctx["device_id"], {"command_execution": True})
    payload = {
        "command_type": "run_command_unprivileged",
        "payload": {"data": {"command": "whoami"}},
    }
    denied = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands",
        json=payload,
        headers=ctx["auth_headers"],
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["missing_permissions"] == ["root_access"]

    _set_device_os(ctx["device_id"], "Android 14")
    _set_permissions(ctx["device_id"], {"command_execution": True})
    denied_android = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands",
        json=payload,
        headers=ctx["auth_headers"],
    )
    assert denied_android.status_code == 403
    assert denied_android.json()["detail"]["missing_permissions"] == ["manage_access"]

    _set_permissions(ctx["device_id"], {"manage_access": True})
    allowed_android = client.post(
        f"/api/v1/devices/{ctx['device_id']}/commands",
        json=payload,
        headers=ctx["auth_headers"],
    )
    assert allowed_android.status_code == 201, allowed_android.text
    assert allowed_android.json()["command_type"] == "run_command_unprivileged"


def test_android_update_commands_use_manage_access_grant(
    client: TestClient,
) -> None:
    """Android update/rollback queue with manage_access, not root_access."""
    ctx = _setup_site_and_device(client)
    device_id = ctx["device_id"]
    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter(Device.device_id == device_id).first()
        assert device is not None
        device.os_details = "Android 14"
        device.device_permissions = {
            "root_access": False,
            "manage_access": True,
        }
        db.commit()
    finally:
        db.close()

    manage_commands = (
        "update_app",
        "rollback_app",
        "update_config",
        "restart_agent",
    )
    for command_type in manage_commands:
        resp = client.post(
            f"/api/v1/devices/{device_id}/commands",
            json={"command_type": command_type, "payload": {"data": {}}},
            headers=ctx["auth_headers"],
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["command_type"] == command_type

    _set_permissions(
        device_id,
        {"root_access": False, "manage_access": False},
    )
    denied = client.post(
        f"/api/v1/devices/{device_id}/commands",
        json={"command_type": "update_app", "payload": {"data": {}}},
        headers=ctx["auth_headers"],
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["missing_permissions"] == ["manage_access"]


def test_queueing_command_sends_wakeup(client, monkeypatch) -> None:
    """Queuing a command triggers a best-effort silent wake-up."""
    from homepot.database import SessionLocal
    from homepot.models import Device

    wakeup = AsyncMock()
    wakeup.return_value = None
    monkeypatch.setattr(
        "homepot.app.api.API_v1.Endpoints.DeviceCommandsEndpoint.send_command_wakeup",
        wakeup,
    )

    ctx = _setup_site_and_device(client)
    device_id = ctx["device_id"]

    db = SessionLocal()
    try:
        device = db.query(Device).filter(Device.device_id == device_id).first()
        assert device is not None
        device.push_channel = "fcm"
        device.push_token = "tok-wakeup-test"
        db.commit()
    finally:
        db.close()

    resp = client.post(
        f"/api/v1/devices/{device_id}/commands",
        json={"command_type": "ping", "payload": {}},
        headers=ctx["auth_headers"],
    )
    assert resp.status_code == 201
    wakeup.assert_awaited_once()


def test_command_history_endpoint(client: TestClient) -> None:
    """GET /devices/device/{device_id}/commands returns command history."""
    ctx = _setup_site_and_device(client)
    h = ctx["auth_headers"]
    device_id = ctx["device_id"]

    cmd1 = _queue_command(client, device_id, h, "ping")
    cmd2 = _queue_command(client, device_id, h, "ping")

    resp = client.get(f"/api/v1/devices/device/{device_id}/commands", headers=h)
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert len(data) >= 2

    # Most recent command first (desc by created_at)
    assert data[0]["command_type"] == "ping"
    assert data[1]["command_type"] == "ping"
    assert data[0]["command_id"] == cmd2
    assert data[1]["command_id"] == cmd1

    # Verify all expected fields
    cmd = data[0]
    assert "command_id" in cmd
    assert "command_type" in cmd
    assert "status" in cmd
    assert cmd["status"] == "pending"
    assert "payload" in cmd
    assert "created_at" in cmd
    assert "executed_at" in cmd  # None for pending


def test_command_history_unauthorized(client: TestClient) -> None:
    """Command history endpoints return 401 without auth."""
    resp = client.get("/api/v1/devices/device/unknown/commands")
    assert resp.status_code == 401
    resp = client.get("/api/v1/devices/device/unknown/commands/some-id")
    assert resp.status_code == 401


def test_command_history_respects_limit_and_offset(client: TestClient) -> None:
    """The history list honours ``limit``/``offset`` and clamps bad values."""
    ctx = _setup_site_and_device(client)
    device_id = ctx["device_id"]
    h = ctx["auth_headers"]

    cmd_ids = [_queue_command(client, device_id, h, "ping") for _ in range(3)]

    resp = client.get(
        f"/api/v1/devices/device/{device_id}/commands",
        params={"limit": 1},
        headers=h,
    )
    assert resp.status_code == 200
    assert [c["command_id"] for c in resp.json()] == [cmd_ids[-1]]

    resp = client.get(
        f"/api/v1/devices/device/{device_id}/commands",
        params={"limit": 1, "offset": 1},
        headers=h,
    )
    assert resp.status_code == 200
    assert [c["command_id"] for c in resp.json()] == [cmd_ids[-2]]

    # Out-of-range values are clamped rather than rejected.
    resp = client.get(
        f"/api/v1/devices/device/{device_id}/commands",
        params={"limit": 0, "offset": -10},
        headers=h,
    )
    assert resp.status_code == 200
    assert len(resp.json()) == 1


def test_command_history_compact_result_and_detail_endpoint(
    client: TestClient,
) -> None:
    """The list carries a summary; the detail endpoint carries full output."""
    ctx = _setup_site_and_device(client)
    device_id = ctx["device_id"]
    h = ctx["auth_headers"]
    dheaders = _device_headers(ctx)

    cmd_id = _queue_command(client, device_id, h, "ping")
    long_stdout = "winget output " * 1000
    resp = client.put(
        f"/api/v1/devices/{cmd_id}/status",
        json={
            "status": "completed",
            "result": {
                "exit_code": 0,
                "stdout": long_stdout,
                "stderr": "",
                "message": "Installed",
                "truncated": False,
            },
        },
        headers=dheaders,
    )
    assert resp.status_code == 200

    row = next(c for c in _history_for(client, ctx) if c["command_id"] == cmd_id)
    assert row["result"]["message"] == "Installed"
    assert row["result"]["exit_code"] == 0
    assert "stdout" not in row["result"]
    assert "stderr" not in row["result"]

    detail = client.get(
        f"/api/v1/devices/device/{device_id}/commands/{cmd_id}", headers=h
    )
    assert detail.status_code == 200
    assert detail.json()["result"]["stdout"] == long_stdout

    missing = client.get(
        f"/api/v1/devices/device/{device_id}/commands/does-not-exist", headers=h
    )
    assert missing.status_code == 404


def test_command_history_compact_result_caps_long_error(client: TestClient) -> None:
    """Long summary strings are capped in the list response."""
    ctx = _setup_site_and_device(client)
    device_id = ctx["device_id"]
    h = ctx["auth_headers"]
    dheaders = _device_headers(ctx)

    cmd_id = _queue_command(client, device_id, h, "ping")
    resp = client.put(
        f"/api/v1/devices/{cmd_id}/status",
        json={"status": "failed", "result": {"error": "e" * 2000}},
        headers=dheaders,
    )
    assert resp.status_code == 200

    row = next(c for c in _history_for(client, ctx) if c["command_id"] == cmd_id)
    summary = row["result"]["error"]
    assert len(summary) <= 500
    assert summary.endswith("...")

    detail = client.get(
        f"/api/v1/devices/device/{device_id}/commands/{cmd_id}", headers=h
    )
    assert detail.status_code == 200
    assert detail.json()["result"]["error"] == "e" * 2000


def test_stream_command_result_yields_result(client: TestClient) -> None:
    """The SSE stream yields the result once the command is terminal."""
    ctx = _setup_site_and_device(client)
    h = ctx["auth_headers"]
    device_id = ctx["device_id"]

    command_id = _queue_command(client, device_id, h, "ping")

    # Mark the command completed directly in the DB.
    db = homepot.database.SessionLocal()
    try:
        cmd = (
            db.query(DeviceCommand)
            .filter(DeviceCommand.command_id == command_id)
            .first()
        )
        assert cmd is not None
        cmd.status = CommandStatus.COMPLETED.value
        cmd.result = {"message": "pong"}
        db.commit()
    finally:
        db.close()

    resp = client.get(
        f"/api/v1/devices/device/{device_id}/commands/{command_id}/stream",
        headers=h,
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    body = resp.text
    assert "event: result" in body
    assert "pong" in body


def test_expire_stale_commands(client: TestClient) -> None:
    """expire_stale_commands marks old PENDING commands as EXPIRED."""
    ctx = _setup_site_and_device(client)
    h = ctx["auth_headers"]
    device_id = ctx["device_id"]

    cmd_id = _queue_command(client, device_id, h, "ping")

    # Directly manipulate the command's created_at to be in the past
    db = homepot.database.SessionLocal()
    try:
        cmd = db.query(DeviceCommand).filter(DeviceCommand.command_id == cmd_id).first()
        assert cmd is not None
        cmd.created_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
    finally:
        db.close()

    # Run expiry with a short TTL
    async def _expire():
        svc = await homepot.database.get_database_service()
        return await svc.expire_stale_commands(ttl_seconds=60)

    expired_count = asyncio.run(_expire())
    assert expired_count >= 1

    # Verify the command is now expired
    db = homepot.database.SessionLocal()
    try:
        cmd = db.query(DeviceCommand).filter(DeviceCommand.command_id == cmd_id).first()
        assert cmd is not None
        assert cmd.status == CommandStatus.EXPIRED
    finally:
        db.close()


def test_expire_stale_enrolment_intents(client: TestClient) -> None:
    """expire_stale_enrolment_intents marks past-expiry intents as EXPIRED."""
    ctx = _setup_site_and_device(client)
    site_id = ctx["site_id"]

    db = homepot.database.SessionLocal()
    intent_id = None
    try:
        site = db.query(Site).filter(Site.site_id == site_id).first()
        assert site is not None

        # Create an intent that expired 1 hour ago
        intent = EnrolmentIntent(
            intent_id="test-expired-intent",
            site_id=site.id,
            enrolment_method="pre-provisioned",
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
            creator_id=1,  # admin user
            status=EnrolmentIntentStatus.PENDING,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(intent)

        # Create a non-expired intent for comparison
        active_intent = EnrolmentIntent(
            intent_id="test-active-intent",
            site_id=site.id,
            enrolment_method="pre-provisioned",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
            creator_id=1,
            status=EnrolmentIntentStatus.PENDING,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(active_intent)
        db.commit()
        intent_id = intent.intent_id
    finally:
        db.close()

    async def _expire():
        svc = await homepot.database.get_database_service()
        return await svc.expire_stale_enrolment_intents()

    expired_count = asyncio.run(_expire())
    assert expired_count >= 1

    db = homepot.database.SessionLocal()
    try:
        expired = (
            db.query(EnrolmentIntent)
            .filter(EnrolmentIntent.intent_id == intent_id)
            .first()
        )
        assert expired is not None
        assert expired.status == EnrolmentIntentStatus.EXPIRED

        active = (
            db.query(EnrolmentIntent)
            .filter(EnrolmentIntent.intent_id == "test-active-intent")
            .first()
        )
        assert active is not None
        assert active.status == EnrolmentIntentStatus.PENDING
    finally:
        db.close()


def test_agent_list_includes_modern_state_fields(client: TestClient) -> None:
    """GET /agents returns lifecycle_state, connectivity_state, health_state."""
    ctx = _setup_site_and_device(client)
    h = ctx["auth_headers"]
    device_id = ctx["device_id"]

    resp = client.get("/api/v1/agents", headers=h)
    assert resp.status_code == 200
    agents = resp.json().get("agents", [])
    assert len(agents) > 0

    agent = next((a for a in agents if a["device_id"] == device_id), None)
    assert agent is not None, f"Device {device_id} not found in agent list"

    assert "lifecycle_state" in agent
    assert "connectivity_state" in agent
    assert "health_state" in agent
    assert "state" not in agent  # deprecated field removed

    assert agent["lifecycle_state"] in (
        "pending",
        "active",
        "suspended",
        "unpaired",
    )
    assert agent["connectivity_state"] in ("unknown", "online", "offline")
    assert agent["health_state"] in (
        "healthy",
        "warning",
        "error",
        "maintenance",
        "unknown",
    )
    assert "device_id" in agent
    assert "config_version" in agent
    assert "last_health_check" in agent
    assert "uptime" in agent


def test_agent_detail_includes_modern_state_fields(client: TestClient) -> None:
    """GET /agents/{device_id} returns lifecycle_state, connectivity_state, health_state."""
    ctx = _setup_site_and_device(client)
    h = ctx["auth_headers"]
    device_id = ctx["device_id"]

    resp = client.get(f"/api/v1/agents/{device_id}", headers=h)
    assert resp.status_code == 200
    data = resp.json()

    assert "lifecycle_state" in data
    assert "connectivity_state" in data
    assert "health_state" in data
    assert "state" not in data  # deprecated field removed

    assert data["lifecycle_state"] in (
        "pending",
        "active",
        "suspended",
        "unpaired",
    )
    assert data["connectivity_state"] in ("unknown", "online", "offline")
    assert data["device_id"] == device_id


def _device_headers(ctx: Dict[str, Any]) -> Dict[str, str]:
    """Build the device auth headers for a setup context."""
    return {
        "X-Device-ID": ctx["device_id"],
        "X-API-Key": ctx["api_key"],
    }


def _history_for(client: TestClient, ctx: Dict[str, Any]) -> list:
    """Return the command history list for the setup device."""
    resp = client.get(
        f"/api/v1/devices/device/{ctx['device_id']}/commands",
        headers=ctx["auth_headers"],
    )
    assert resp.status_code == 200
    return resp.json()


def test_command_lifecycle_timestamps(client: TestClient) -> None:
    """PENDING → SENT → COMPLETED records sent_at and executed_at."""
    ctx = _setup_site_and_device(client)
    device_id = ctx["device_id"]
    dheaders = _device_headers(ctx)

    cmd_id = _queue_command(client, device_id, ctx["auth_headers"], "ping")

    history = _history_for(client, ctx)
    row = next(c for c in history if c["command_id"] == cmd_id)
    assert row["sent_at"] is None
    assert row["executed_at"] is None

    # Ack the command → SENT, sent_at stamped
    resp = client.post(
        f"/api/v1/devices/{device_id}/commands/{cmd_id}/ack", headers=dheaders
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "sent"

    history = _history_for(client, ctx)
    row = next(c for c in history if c["command_id"] == cmd_id)
    assert row["sent_at"] is not None
    assert row["executed_at"] is None

    # Report COMPLETED with a device-reported executed_at
    executed_at = datetime.now(timezone.utc).isoformat()
    resp = client.put(
        f"/api/v1/devices/{cmd_id}/status",
        json={
            "status": "completed",
            "result": {"message": "pong"},
            "executed_at": executed_at,
        },
        headers=dheaders,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"

    history = _history_for(client, ctx)
    row = next(c for c in history if c["command_id"] == cmd_id)
    assert row["sent_at"] is not None
    stored = datetime.fromisoformat(row["executed_at"])
    expected = (
        datetime.fromisoformat(executed_at)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )
    assert abs((stored - expected).total_seconds()) < 5


def test_command_status_defaults_executed_at_to_server_time(client: TestClient) -> None:
    """PUT /status without executed_at records the server clock."""
    ctx = _setup_site_and_device(client)
    device_id = ctx["device_id"]
    dheaders = _device_headers(ctx)

    cmd_id = _queue_command(client, device_id, ctx["auth_headers"], "ping")

    resp = client.put(
        f"/api/v1/devices/{cmd_id}/status",
        json={"status": "failed", "result": {"error": "boom"}},
        headers=dheaders,
    )
    assert resp.status_code == 200

    history = _history_for(client, ctx)
    row = next(c for c in history if c["command_id"] == cmd_id)
    assert row["status"] == "failed"
    assert row["executed_at"] is not None


def test_command_expiry_records_executed_at(client: TestClient) -> None:
    """Expired commands are stamped with executed_at."""
    ctx = _setup_site_and_device(client)
    device_id = ctx["device_id"]

    cmd_id = _queue_command(client, device_id, ctx["auth_headers"], "ping")

    db = homepot.database.SessionLocal()
    try:
        cmd = db.query(DeviceCommand).filter(DeviceCommand.command_id == cmd_id).first()
        assert cmd is not None
        cmd.created_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
    finally:
        db.close()

    async def _expire():
        svc = await homepot.database.get_database_service()
        return await svc.expire_stale_commands(ttl_seconds=60)

    expired_count = asyncio.run(_expire())
    assert expired_count >= 1

    db = homepot.database.SessionLocal()
    try:
        cmd = db.query(DeviceCommand).filter(DeviceCommand.command_id == cmd_id).first()
        assert cmd is not None
        assert cmd.status == CommandStatus.EXPIRED
        assert cmd.executed_at is not None
    finally:
        db.close()


def test_cancel_pending_command(client: TestClient) -> None:
    """An operator can cancel a command that is still PENDING."""
    ctx = _setup_site_and_device(client)
    h = ctx["auth_headers"]
    device_id = ctx["device_id"]

    cmd_id = _queue_command(client, device_id, h, "ping")

    resp = client.post(
        f"/api/v1/devices/{device_id}/commands/{cmd_id}/cancel", headers=h
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    assert resp.json()["command_id"] == cmd_id

    db = homepot.database.SessionLocal()
    try:
        cmd = db.query(DeviceCommand).filter(DeviceCommand.command_id == cmd_id).first()
        assert cmd is not None
        assert cmd.status == CommandStatus.CANCELLED
    finally:
        db.close()


def test_ack_does_not_regress_completed_command(client: TestClient) -> None:
    """A delayed ACK must not move a terminal command back to SENT."""
    ctx = _setup_site_and_device(client)
    h = ctx["auth_headers"]
    device_id = ctx["device_id"]
    dheaders = _device_headers(ctx)
    cmd_id = _queue_command(client, device_id, h, "ping")

    resp = client.put(
        f"/api/v1/devices/{cmd_id}/status",
        json={"status": "completed", "result": {"message": "pong"}},
        headers=dheaders,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"

    resp = client.post(
        f"/api/v1/devices/{device_id}/commands/{cmd_id}/ack", headers=dheaders
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"

    db = homepot.database.SessionLocal()
    try:
        cmd = db.query(DeviceCommand).filter(DeviceCommand.command_id == cmd_id).first()
        assert cmd is not None
        assert cmd.status == CommandStatus.COMPLETED
    finally:
        db.close()


def test_cancel_after_ack(client: TestClient) -> None:
    """An operator can cancel a SENT (acknowledged) command that is hung."""
    ctx = _setup_site_and_device(client)
    h = ctx["auth_headers"]
    device_id = ctx["device_id"]
    api_key = ctx["api_key"]
    device_headers = {"X-Device-ID": device_id, "X-API-Key": api_key}

    cmd_id = _queue_command(client, device_id, h, "ping")

    # Device acks -> SENT
    resp = client.post(
        f"/api/v1/devices/{device_id}/commands/{cmd_id}/ack", headers=device_headers
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "sent"

    # Operator cancels the hung SENT command
    resp = client.post(
        f"/api/v1/devices/{device_id}/commands/{cmd_id}/cancel", headers=h
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"

    db = homepot.database.SessionLocal()
    try:
        cmd = db.query(DeviceCommand).filter(DeviceCommand.command_id == cmd_id).first()
        assert cmd is not None
        assert cmd.status == CommandStatus.CANCELLED
    finally:
        db.close()


def test_cancel_idempotent_on_terminal(client: TestClient) -> None:
    """Cancelling an already-terminal command is a no-op, not an error."""
    ctx = _setup_site_and_device(client)
    h = ctx["auth_headers"]
    device_id = ctx["device_id"]
    api_key = ctx["api_key"]
    device_headers = {"X-Device-ID": device_id, "X-API-Key": api_key}

    cmd_id = _queue_command(client, device_id, h, "ping")

    # Complete it via device status update
    resp = client.put(
        f"/api/v1/devices/{cmd_id}/status",
        json={"status": "completed", "result": {"ok": True}},
        headers=device_headers,
    )
    assert resp.status_code == 200

    # Cancelling an already-completed command returns it unchanged
    resp = client.post(
        f"/api/v1/devices/{device_id}/commands/{cmd_id}/cancel", headers=h
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"

    db = homepot.database.SessionLocal()
    try:
        cmd = db.query(DeviceCommand).filter(DeviceCommand.command_id == cmd_id).first()
        assert cmd is not None
        assert cmd.status == CommandStatus.COMPLETED
    finally:
        db.close()


def test_cancel_requires_operator_auth(client: TestClient) -> None:
    """Cancelling a command without operator authorisation is forbidden."""
    ctx = _setup_site_and_device(client)
    device_id = ctx["device_id"]
    cmd_id = _queue_command(client, device_id, ctx["auth_headers"], "ping")

    # No auth at all
    resp = client.post(f"/api/v1/devices/{device_id}/commands/{cmd_id}/cancel")
    assert resp.status_code == 401


def test_suspended_device_auth_returns_423_and_recovers_after_resume(
    client: TestClient,
) -> None:
    """Suspended devices are 423 Locked (recoverable); unpaired devices are 403."""
    ctx = _setup_site_and_device(client)
    headers = _device_headers(ctx)
    pending = "/api/v1/devices/pending"

    assert client.get(pending, headers=headers).status_code == 200

    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter(Device.device_id == ctx["device_id"]).first()
        assert device is not None
        device.lifecycle_state = LifecycleState.SUSPENDED.value
        device.is_active = False
        db.commit()
    finally:
        db.close()

    resp = client.get(pending, headers=headers)
    assert resp.status_code == 423
    assert "suspended" in resp.json()["detail"].lower()

    resume = client.post(
        f"/api/v1/devices/device/{ctx['device_id']}/resume",
        json={"reason": "test resume"},
        headers=ctx["auth_headers"],
    )
    assert resume.status_code == 200, resume.text
    assert client.get(pending, headers=headers).status_code == 200

    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter(Device.device_id == ctx["device_id"]).first()
        assert device is not None
        device.lifecycle_state = LifecycleState.UNPAIRED.value
        device.is_active = False
        db.commit()
    finally:
        db.close()

    resp = client.get(pending, headers=headers)
    assert resp.status_code == 403
    assert "unpaired" in resp.json()["detail"]


def test_suspended_device_stays_visible_for_resume(client: TestClient) -> None:
    """The fleet list keeps suspended devices so operators can resume them."""
    ctx = _setup_site_and_device(client)
    resp = client.post(
        f"/api/v1/devices/device/{ctx['device_id']}/suspend",
        json={"reason": "visibility"},
        headers=ctx["auth_headers"],
    )
    assert resp.status_code == 200, resp.text

    listed = client.get("/api/v1/devices/device", headers=ctx["auth_headers"])
    assert listed.status_code == 200, listed.text
    by_id = {d["device_id"]: d for d in listed.json()["devices"]}
    assert ctx["device_id"] in by_id
    assert by_id[ctx["device_id"]]["lifecycle_state"] == "suspended"
