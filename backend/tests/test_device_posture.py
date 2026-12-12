"""Tests for the device security-posture endpoint and storage."""

import asyncio
import os
import tempfile

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from homepot.app.api.API_v1.Endpoints.AgentPostureEndpoint import _scalars
from homepot.app.auth_utils import hash_password
from homepot.app.models.AnalyticsModel import DevicePostureEvent
from homepot.config import reload_settings
import homepot.database
from homepot.models import Base, Device, LifecycleState, Site


@pytest.fixture(autouse=True)
def mock_db_url(monkeypatch):
    """Use a temporary database for posture endpoint tests."""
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


def _seed_site(site_code: str = "site-posture-1") -> Site:
    """Seed a site record."""
    db = homepot.database.SessionLocal()
    try:
        site = Site(site_id=site_code, name="Posture Test Site", location="Lab")
        db.add(site)
        db.commit()
        db.refresh(site)
        return site
    finally:
        db.close()


def _create_device(device_id: str, site_pk: int, api_key: str = "test-api-key") -> str:
    """Create an active device row linked to a site primary key."""
    db = homepot.database.SessionLocal()
    try:
        db.add(
            Device(
                device_id=device_id,
                name="Posture Device",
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


def _device_headers(device_id: str, api_key: str) -> dict[str, str]:
    return {"X-Device-ID": device_id, "X-API-Key": api_key}


def test_scalars_extraction_ignores_wrong_types() -> None:
    """Scalar extraction keeps only well-typed signal values."""
    context = {
        "av_status": "no",
        "firewall_status": "yes",
        "active_threat_count": 3,
        "av_definitions_age_days": "not-an-int",
        "disk_encryption_status": "yes",
        "arbitrary": "ignored",
    }
    scalars = _scalars(context)

    assert scalars["av_status"] == "no"
    assert scalars["firewall_status"] == "yes"
    assert scalars["active_threat_count"] == 3
    assert scalars["disk_encryption_status"] == "yes"
    assert "av_definitions_age_days" not in scalars  # non-int dropped
    assert "arbitrary" not in scalars


def test_posture_report_stores_scalar_columns(client: TestClient) -> None:
    """POST /agent/posture persists a row with promoted scalar columns."""
    site = _seed_site()
    api_key = _create_device("agent-posture-1", int(site.id))

    response = client.post(
        "/api/v1/agent/posture",
        headers=_device_headers("agent-posture-1", api_key),
        json={
            "device_id": "agent-posture-1",
            "level": "warning",
            "message": "Security check: antivirus disabled",
            "context": {
                "av_status": "no",
                "firewall_status": "no",
                "active_threat_count": 4,
                "av_definitions_age_days": 20,
                "disk_encryption_status": "yes",
                "secure_boot_status": "no",
                "pending_reboot": "yes",
                "network_quality_status": "good",
            },
        },
    )

    assert response.status_code == 200
    db = homepot.database.SessionLocal()
    try:
        device = db.query(Device).filter_by(device_id="agent-posture-1").one()
        event = db.query(DevicePostureEvent).filter_by(device_id=int(device.id)).one()
        assert event.level == "warning"
        assert event.av_status == "no"
        assert event.firewall_status == "no"
        assert event.active_threat_count == 4
        assert event.av_definitions_age_days == 20
        assert event.disk_encryption_status == "yes"
        assert event.secure_boot_status == "no"
        assert event.pending_reboot == "yes"
        assert event.network_quality_status == "good"
        assert event.context["av_status"] == "no"
    finally:
        db.close()


def test_posture_report_requires_device_credentials(client: TestClient) -> None:
    """POST /agent/posture rejects requests without device credentials."""
    response = client.post(
        "/api/v1/agent/posture",
        json={"device_id": "agent-posture-1", "level": "info", "message": "x"},
    )

    assert response.status_code == 401
