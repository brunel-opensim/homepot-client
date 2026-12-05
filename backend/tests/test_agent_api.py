"""Tests for the agent device DNA registration API."""

import asyncio
import os
import tempfile

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from homepot.app.auth_utils import hash_password
from homepot.app.models.AnalyticsModel import DeviceMetrics
from homepot.config import reload_settings
import homepot.database
from homepot.models import Base, Device, Job, LifecycleState, Site


@pytest.fixture(autouse=True)
def mock_db_url(monkeypatch):
    """Use a temporary database for agent API tests."""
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


def _seed_site(site_code: str = "site-agent-1") -> Site:
    """Seed a site record for registration tests."""
    db = homepot.database.SessionLocal()
    try:
        site = Site(site_id=site_code, name="Agent Test Site", location="Lab")
        db.add(site)
        db.commit()
        db.refresh(site)
        return site
    finally:
        db.close()


def _device_headers(device_id: str, api_key: str) -> dict[str, str]:
    return {"X-Device-ID": device_id, "X-API-Key": api_key}


def _create_device(device_id: str, site_pk: int, api_key: str = "test-api-key") -> str:
    """Create a device row linked to a site primary key."""
    db = homepot.database.SessionLocal()
    try:
        db.add(
            Device(
                device_id=device_id,
                name="Agent Device",
                device_type="pos_terminal",
                site_id=site_pk,
                api_key_hash=hash_password(api_key),
                is_active=True,
                lifecycle_state=LifecycleState.ACTIVE.value,
            )
        )
        db.commit()
    finally:
        db.close()
    return api_key


def _set_device_permissions(device_id: str, permissions: dict[str, bool]) -> None:
    """Set the device_permissions JSON column for a device row."""
    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter(Device.device_id == device_id).first()
        assert device is not None
        device.device_permissions = permissions
        db.commit()
    finally:
        db.close()


def _grant_monitor(device_id: str) -> None:
    """Grant the Monitor (read-only diagnostics) tier to a device row."""
    _set_device_permissions(
        device_id,
        {
            "command_execution": True,
            "process_monitoring": True,
            "filesystem_access": True,
            "network_monitoring": True,
        },
    )


def _create_job_for_device(
    device_id: str, job_id: str, action: str, status: str = "completed"
) -> None:
    """Insert a Job row linked to a device."""
    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter(Device.device_id == device_id).first()
        assert device is not None
        db.add(
            Job(
                job_id=job_id,
                action=action,
                status=status,
                priority="low",
                site_id=int(device.site_id),
                device_id=int(device.id),
                created_by=1,
            )
        )
        db.commit()
    finally:
        db.close()


def test_device_dna_requires_device_credentials(client: TestClient):
    """Device DNA updates require credentials issued during provisioning."""
    response = client.post(
        "/api/v1/agent/device-dna",
        json={
            "device_id": "agent-device-1",
            "mac_address": "00:11:22:33:44:55",
            "os_details": "Windows 11",
            "local_ip": "192.168.1.20",
            "wan_ip": "203.0.113.10",
        },
    )

    assert response.status_code == 401


def test_device_dna_updates_provisioned_device(client: TestClient):
    """Device DNA endpoint should update a device created during provisioning."""
    site = _seed_site("site-agent-1")
    api_key = "test-api-key"
    db = homepot.database.SessionLocal()
    try:
        db.add(
            Device(
                device_id="agent-device-1",
                name="Front POS",
                device_type="pos_terminal",
                site_id=int(site.id),
                api_key_hash=hash_password(api_key),
                is_active=True,
                lifecycle_state=LifecycleState.ACTIVE.value,
            )
        )
        db.commit()
    finally:
        db.close()

    response = client.post(
        "/api/v1/agent/device-dna",
        json={
            "device_id": "agent-device-1",
            "site_id": "site-agent-1",
            "device_name": "Front POS",
            "device_type": "pos_terminal",
            "mac_address": "00:11:22:33:44:55",
            "os_details": "Windows 11",
            "local_ip": "192.168.1.20",
            "wan_ip": "203.0.113.10",
        },
        headers=_device_headers("agent-device-1", api_key),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["data"]["device_id"] == "agent-device-1"
    assert payload["data"]["created"] is False


def test_device_dna_updates_existing_device(client: TestClient):
    """Device DNA endpoint should update DNA fields for existing device records."""
    site = _seed_site("site-agent-2")

    db = homepot.database.SessionLocal()
    try:
        device = Device(
            device_id="agent-device-2",
            name="Agent Device",
            device_type="pos_terminal",
            site_id=int(site.id),
            api_key_hash=hash_password("test-api-key"),
            is_active=True,
            lifecycle_state=LifecycleState.ACTIVE.value,
        )
        db.add(device)
        db.commit()
    finally:
        db.close()

    response = client.post(
        "/api/v1/agent/device-dna",
        json={
            "device_id": "agent-device-2",
            "mac_address": "AA:BB:CC:DD:EE:FF",
            "os_details": "Ubuntu 22.04",
            "local_ip": "10.0.0.20",
            "wan_ip": "198.51.100.20",
        },
        headers=_device_headers("agent-device-2", "test-api-key"),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["data"]["device_id"] == "agent-device-2"
    assert payload["data"]["created"] is False


def test_job_history_returns_device_jobs(client: TestClient):
    """GET /api/v1/agent/{device_id}/jobs returns the device's job history."""
    site = _seed_site("site-jobs-1")
    api_key = _create_device("jobs-device-1", int(site.id))
    _grant_monitor("jobs-device-1")
    _create_job_for_device(
        "jobs-device-1", "job-1", action="Log Rotation", status="completed"
    )
    _create_job_for_device(
        "jobs-device-1", "job-2", action="Security Scan", status="failed"
    )

    response = client.get(
        "/api/v1/agent/jobs-device-1/jobs?limit=10",
        headers=_device_headers("jobs-device-1", api_key),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    jobs = payload["data"]
    assert [j["action"] for j in jobs] == ["Security Scan", "Log Rotation"]
    assert jobs[0]["status"] == "failed"
    assert jobs[0]["priority"] == "low"
    assert jobs[0]["job_id"] == "job-2"
    assert jobs[1]["status"] == "completed"
    assert jobs[1]["job_id"] == "job-1"


def test_job_history_requires_monitor_permission(client: TestClient):
    """Job history reads are gated behind the Monitor permission tier."""
    site = _seed_site("site-jobs-2")
    api_key = _create_device("jobs-device-2", int(site.id))

    response = client.get(
        "/api/v1/agent/jobs-device-2/jobs",
        headers=_device_headers("jobs-device-2", api_key),
    )

    assert response.status_code == 403


def test_job_history_rejects_other_devices(client: TestClient):
    """A device can only read its own job history."""
    site = _seed_site("site-jobs-3")
    _create_device("jobs-device-3", int(site.id))
    api_key = _create_device("jobs-device-4", int(site.id))
    _grant_monitor("jobs-device-4")

    response = client.get(
        "/api/v1/agent/jobs-device-3/jobs",
        headers=_device_headers("jobs-device-4", api_key),
    )

    assert response.status_code == 403


def test_telemetry_persists_security_fields(client: TestClient):
    """Agent telemetry stores antivirus posture in extra_metrics."""
    site = _seed_site("site-security-1")
    api_key = _create_device("agent-security-1", int(site.id))

    response = client.post(
        "/api/v1/agent/telemetry",
        headers=_device_headers("agent-security-1", api_key),
        json={
            "device_id": "agent-security-1",
            "cpu_usage": 10.0,
            "memory_usage": 20.0,
            "disk_usage": 30.0,
            "av_status": "no",
            "av_real_time_protection": "yes",
            "av_definitions_age_days": 12,
            "active_threat_count": 2,
            "agent_file_integrity": "match",
            "os_security_update_age_days": 10,
        },
    )

    assert response.status_code == 200
    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter_by(device_id="agent-security-1").one()
        metric = db.query(DeviceMetrics).filter_by(device_id=int(device.id)).one()
        assert metric.extra_metrics["av_status"] == "no"
        assert metric.extra_metrics["av_real_time_protection"] == "yes"
        assert metric.extra_metrics["av_definitions_age_days"] == 12
        assert metric.extra_metrics["active_threat_count"] == 2
        assert metric.extra_metrics["agent_file_integrity"] == "match"
        assert metric.extra_metrics["os_security_update_age_days"] == 10
    finally:
        db.close()


def _set_agent_version(device_id: str, version: str) -> None:
    """Set the stored agent version used as the integrity baseline key."""
    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter_by(device_id=device_id).one()
        device.config = {**(device.config or {}), "agent_version": version}
        db.commit()
    finally:
        db.close()


def _post_integrity_telemetry(client: TestClient, device_id: str, digest: str) -> None:
    """Post one telemetry entry carrying an agent integrity digest."""
    response = client.post(
        "/api/v1/agent/telemetry",
        headers=_device_headers(device_id, "test-api-key"),
        json={
            "device_id": device_id,
            "cpu_usage": 10.0,
            "memory_usage": 20.0,
            "disk_usage": 30.0,
            "agent_file_integrity_digest": digest,
            "agent_file_integrity_scope": "source",
            "agent_file_integrity_file_count": 7,
        },
    )
    assert response.status_code == 200


def _integrity_verdicts(device_id: str) -> list[str]:
    """Return the stored integrity verdicts for a device, oldest first."""
    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter_by(device_id=device_id).one()
        metrics = (
            db.query(DeviceMetrics)
            .filter_by(device_id=int(device.id))
            .order_by(DeviceMetrics.id.asc())
            .all()
        )
        return [m.extra_metrics["agent_file_integrity"] for m in metrics]
    finally:
        db.close()


def test_telemetry_derives_agent_integrity_from_baseline(client: TestClient):
    """The first digest seeds a baseline; later changes are mismatches."""
    site = _seed_site("site-integrity-1")
    _create_device("agent-integrity-1", int(site.id))
    _set_agent_version("agent-integrity-1", "0.3.50")

    _post_integrity_telemetry(client, "agent-integrity-1", "a" * 64)
    _post_integrity_telemetry(client, "agent-integrity-1", "a" * 64)
    _post_integrity_telemetry(client, "agent-integrity-1", "b" * 64)

    assert _integrity_verdicts("agent-integrity-1") == [
        "unknown",
        "match",
        "mismatch",
    ]


def test_telemetry_integrity_reseeds_on_agent_version_change(client: TestClient):
    """A new agent version reseeds the baseline instead of flagging a mismatch."""
    site = _seed_site("site-integrity-2")
    _create_device("agent-integrity-2", int(site.id))
    _set_agent_version("agent-integrity-2", "0.3.50")

    _post_integrity_telemetry(client, "agent-integrity-2", "a" * 64)
    _post_integrity_telemetry(client, "agent-integrity-2", "b" * 64)
    _set_agent_version("agent-integrity-2", "0.3.51")
    _post_integrity_telemetry(client, "agent-integrity-2", "c" * 64)

    assert _integrity_verdicts("agent-integrity-2") == [
        "unknown",
        "mismatch",
        "unknown",
    ]


def test_telemetry_bulk_derives_agent_integrity(client: TestClient):
    """The bulk path seeds and compares the same way as single telemetry."""
    site = _seed_site("site-integrity-3")
    _create_device("agent-integrity-3", int(site.id))
    _set_agent_version("agent-integrity-3", "0.3.50")

    entry = {
        "device_id": "agent-integrity-3",
        "cpu_usage": 10.0,
        "memory_usage": 20.0,
        "disk_usage": 30.0,
        "agent_file_integrity_digest": "d" * 64,
        "agent_file_integrity_scope": "source",
        "agent_file_integrity_file_count": 7,
    }
    response = client.post(
        "/api/v1/agent/telemetry",
        headers=_device_headers("agent-integrity-3", "test-api-key"),
        json=[entry, entry],
    )

    assert response.status_code == 200
    assert _integrity_verdicts("agent-integrity-3") == ["unknown", "match"]
