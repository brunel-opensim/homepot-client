"""Tests for emailing Site ID and bootstrap key onboarding details."""

import asyncio
import json
import os
import smtplib
import tempfile
from types import SimpleNamespace
from typing import Any, Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from homepot.app.auth_utils import create_access_token
from homepot.app.services import email_service
from homepot.app.services.bootstrap_email_service import build_bootstrap_enrolment_email
from homepot.app.services.email_service import (
    EmailDeliveryError,
    EmailNotConfiguredError,
    send_email,
)
from homepot.config import EmailSettings, Settings, reload_settings
import homepot.database
from homepot.models import AuditLog, Base
from homepot.seed_factories import (
    create_site_sync,
    create_tenant_sync,
    create_user_sync,
)

SITE_ID = "smoke-site-001"
EMAIL_URL = f"/api/v1/sites/{SITE_ID}/bootstrap-key/email"
DOWNLOAD_PATH = "/downloads/homepot-agent-0.3.67-windows-x64.exe"


@pytest.fixture(autouse=True)
def file_db(monkeypatch: Any) -> Generator[None, None, None]:
    """Use a temporary SQLite file so sync and async engines share data."""
    monkeypatch.setenv("ENABLE_AGENT_SIMULATION", "false")
    monkeypatch.setenv("EMAIL__ENABLED", "false")
    monkeypatch.setenv("EMAIL__SMTP_HOST", "")
    monkeypatch.setenv("EMAIL__DASHBOARD_BASE_URL", "")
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


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    """Create a test client with application lifespan handlers."""
    from homepot.main import app

    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def seeded_db(file_db: Any) -> Any:
    """Seed a site plus admin, technician, and viewer accounts."""
    db = homepot.database.SessionLocal()
    tenant = create_tenant_sync(db, name="Email Tenant", slug="email-tenant")
    site = create_site_sync(db, site_id=SITE_ID, name="Smoke Site", tenant_id=tenant.id)
    admin = create_user_sync(
        db,
        email="admin@smoke.test",
        username="email_admin",
        password="pass",
        is_admin=True,
        role="Admin",
    )
    technician = create_user_sync(
        db,
        email="technician@smoke.test",
        username="email_tech",
        password="pass",
        role="Technician",
    )
    viewer = create_user_sync(
        db,
        email="viewer@smoke.test",
        username="email_viewer",
        password="pass",
        role="Viewer",
    )
    db.commit()
    result = {
        "site_id_db": site.id,
        "admin_id": admin.id,
        "technician_id": technician.id,
        "viewer_id": viewer.id,
    }
    db.close()
    return result


def _auth_header(email: str) -> dict[str, str]:
    """Build a bearer header for the given user email."""
    token = create_access_token({"sub": email})
    return {"Authorization": f"Bearer {token}"}


def _generate_key(client: TestClient) -> str:
    """Generate a bootstrap key as the seeded admin."""
    response = client.post(
        f"/api/v1/sites/{SITE_ID}/bootstrap-key",
        headers=_auth_header("admin@smoke.test"),
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["bootstrap_key"]


def _email_payload(**overrides: Any) -> dict[str, Any]:
    """Return a valid enrolment-email payload merged with overrides."""
    payload: dict[str, Any] = {
        "recipient_email": "owner@example.com",
        "download_path": DOWNLOAD_PATH,
        "device_label": "Front counter tablet",
        "custom_message": "Install after 5pm.",
    }
    payload.update(overrides)
    return payload


class TestBootstrapKeyEmailEndpoint:
    """Tests for POST /sites/{site_id}/bootstrap-key/email."""

    def test_sends_current_key_and_download_details(
        self, client: TestClient, seeded_db: Any, monkeypatch: Any
    ) -> None:
        """The email contains the current key, download URL, and optional fields."""
        captured: list[dict[str, str]] = []

        def fake_send_email(**kwargs: Any) -> None:
            captured.append(kwargs)

        from homepot.app.api.API_v1.Endpoints import SitesBootstrapKeyEndpoint

        monkeypatch.setattr(SitesBootstrapKeyEndpoint, "send_email", fake_send_email)
        key = _generate_key(client)

        response = client.post(
            EMAIL_URL,
            json=_email_payload(),
            headers=_auth_header("admin@smoke.test"),
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "success"
        assert body["data"]["recipient_email"] == "owner@example.com"
        assert body["data"]["download_path"] == DOWNLOAD_PATH
        assert body["data"]["device_label"] == "Front counter tablet"
        assert key not in response.text

        assert len(captured) == 1
        sent = captured[0]
        assert sent["recipient"] == "owner@example.com"
        assert "Smoke Site" in sent["subject"]
        assert "Front counter tablet" in sent["subject"]
        assert f"Site ID: {SITE_ID}" in sent["body"]
        assert f"Bootstrap Key: {key}" in sent["body"]
        assert f"Download: http://testserver{DOWNLOAD_PATH}" in sent["body"]
        assert "Install after 5pm." in sent["body"]

    def test_uses_configured_dashboard_base_url(
        self, client: TestClient, seeded_db: Any, monkeypatch: Any
    ) -> None:
        """EMAIL__DASHBOARD_BASE_URL controls the download link origin."""
        captured: list[dict[str, str]] = []

        def fake_send_email(**kwargs: Any) -> None:
            captured.append(kwargs)

        from homepot.app.api.API_v1.Endpoints import SitesBootstrapKeyEndpoint

        monkeypatch.setattr(SitesBootstrapKeyEndpoint, "send_email", fake_send_email)
        monkeypatch.setenv("EMAIL__DASHBOARD_BASE_URL", "https://homepot.cabera.com/")
        reload_settings()
        _generate_key(client)

        response = client.post(
            EMAIL_URL,
            json=_email_payload(),
            headers=_auth_header("admin@smoke.test"),
        )

        assert response.status_code == 200, response.text
        assert (
            f"Download: https://homepot.cabera.com{DOWNLOAD_PATH}"
            in captured[0]["body"]
        )

    def test_writes_audit_log_without_bootstrap_key(
        self, client: TestClient, seeded_db: Any, monkeypatch: Any
    ) -> None:
        """A successful send records actor, site, recipient, and download metadata."""
        from homepot.app.api.API_v1.Endpoints import SitesBootstrapKeyEndpoint

        monkeypatch.setattr(SitesBootstrapKeyEndpoint, "send_email", lambda **_: None)
        key = _generate_key(client)

        response = client.post(
            EMAIL_URL,
            json=_email_payload(),
            headers=_auth_header("admin@smoke.test"),
        )
        assert response.status_code == 200, response.text

        db = homepot.database.SessionLocal()
        try:
            log = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
            assert log is not None
            assert log.event_type == "bootstrap_key_emailed"
            assert log.site_id == seeded_db["site_id_db"]
            assert log.user_id == seeded_db["admin_id"]
            metadata = json.dumps(log.event_metadata or {})
            assert "owner@example.com" in metadata
            assert DOWNLOAD_PATH in metadata
            assert "Front counter tablet" in metadata
            assert key not in metadata
        finally:
            db.close()

    def test_technician_can_send_with_fleet_access(
        self, client: TestClient, seeded_db: Any, monkeypatch: Any
    ) -> None:
        """An unconfigured Technician account can send details for a site."""
        from homepot.app.api.API_v1.Endpoints import SitesBootstrapKeyEndpoint

        monkeypatch.setattr(SitesBootstrapKeyEndpoint, "send_email", lambda **_: None)
        _generate_key(client)

        response = client.post(
            EMAIL_URL,
            json=_email_payload(),
            headers=_auth_header("technician@smoke.test"),
        )
        assert response.status_code == 200, response.text

    def test_viewer_is_rejected(
        self, client: TestClient, seeded_db: Any, monkeypatch: Any
    ) -> None:
        """Viewer accounts cannot email a live bootstrap key."""
        from homepot.app.api.API_v1.Endpoints import SitesBootstrapKeyEndpoint

        called = []
        monkeypatch.setattr(
            SitesBootstrapKeyEndpoint,
            "send_email",
            lambda **kwargs: called.append(kwargs),
        )
        _generate_key(client)

        response = client.post(
            EMAIL_URL,
            json=_email_payload(),
            headers=_auth_header("viewer@smoke.test"),
        )
        assert response.status_code == 403, response.text
        assert called == []

    def test_unauthenticated_is_rejected(
        self, client: TestClient, seeded_db: Any
    ) -> None:
        """The endpoint requires an authenticated operator."""
        response = client.post(EMAIL_URL, json=_email_payload())
        assert response.status_code == 401

    def test_missing_bootstrap_key_returns_conflict(
        self, client: TestClient, seeded_db: Any, monkeypatch: Any
    ) -> None:
        """Sending details without a current key returns 409 instead of generating one."""
        from homepot.app.api.API_v1.Endpoints import SitesBootstrapKeyEndpoint

        called = []
        monkeypatch.setattr(
            SitesBootstrapKeyEndpoint,
            "send_email",
            lambda **kwargs: called.append(kwargs),
        )

        response = client.post(
            EMAIL_URL,
            json=_email_payload(),
            headers=_auth_header("admin@smoke.test"),
        )
        assert response.status_code == 409, response.text
        assert "No bootstrap key configured" in response.json()["detail"]
        assert called == []

    def test_unconfigured_email_returns_service_unavailable(
        self, client: TestClient, seeded_db: Any
    ) -> None:
        """When SMTP is not configured the endpoint returns a clear 503."""
        _generate_key(client)

        response = client.post(
            EMAIL_URL,
            json=_email_payload(),
            headers=_auth_header("admin@smoke.test"),
        )
        assert response.status_code == 503, response.text
        assert response.json()["detail"] == "Email delivery is not configured"

    def test_smtp_delivery_failure_returns_bad_gateway(
        self, client: TestClient, seeded_db: Any, monkeypatch: Any
    ) -> None:
        """A failed SMTP delivery is reported as 502."""
        from homepot.app.api.API_v1.Endpoints import SitesBootstrapKeyEndpoint

        def fail_send(**kwargs: Any) -> None:
            raise EmailDeliveryError("smtp failed")

        monkeypatch.setattr(SitesBootstrapKeyEndpoint, "send_email", fail_send)
        _generate_key(client)

        response = client.post(
            EMAIL_URL,
            json=_email_payload(),
            headers=_auth_header("admin@smoke.test"),
        )
        assert response.status_code == 502, response.text

    @pytest.mark.parametrize(
        "bad_path",
        [
            "https://evil.example/file.exe",
            "/downloads/../secret",
            "/downloads/sub/file.exe",
            "/downloads/file.exe?download=1",
            "downloads/file.exe",
            "/downloads/",
            "/downloads/file name.exe",
        ],
    )
    def test_rejects_unsafe_download_paths(
        self, client: TestClient, seeded_db: Any, bad_path: str
    ) -> None:
        """Only one safe relative file path under /downloads/ is accepted."""
        _generate_key(client)

        response = client.post(
            EMAIL_URL,
            json=_email_payload(download_path=bad_path),
            headers=_auth_header("admin@smoke.test"),
        )
        assert response.status_code == 422, response.text

    def test_rejects_invalid_recipient_email(
        self, client: TestClient, seeded_db: Any
    ) -> None:
        """Malformed recipient addresses fail request validation."""
        _generate_key(client)

        response = client.post(
            EMAIL_URL,
            json=_email_payload(recipient_email="not-an-email"),
            headers=_auth_header("admin@smoke.test"),
        )
        assert response.status_code == 422, response.text

    def test_email_endpoint_is_rate_limited(
        self, client: TestClient, seeded_db: Any, monkeypatch: Any
    ) -> None:
        """Sending enrolment details is capped at five requests per minute."""
        from homepot.app.api.API_v1.Endpoints import SitesBootstrapKeyEndpoint

        monkeypatch.setattr(SitesBootstrapKeyEndpoint, "send_email", lambda **_: None)
        _generate_key(client)
        headers = _auth_header("admin@smoke.test")

        statuses = [
            client.post(EMAIL_URL, json=_email_payload(), headers=headers).status_code
            for _ in range(6)
        ]

        assert statuses[:5] == [200] * 5
        assert statuses[-1] == 429


class TestBootstrapEmailContent:
    """Tests for the email template builder."""

    def test_builds_plain_text_email_with_required_fields(self) -> None:
        """The template includes the Site ID, key, link, and setup steps."""
        subject, body = build_bootstrap_enrolment_email(
            site_name="Head Office",
            site_id="SITE-123",
            bootstrap_key="KEY-ABC",
            download_url="https://homepot.cabera.com/downloads/app.exe",
            dashboard_url="https://homepot.cabera.com/",
            device_label="Counter tablet",
            custom_message="Call when installed.",
        )
        assert (
            subject
            == "HOMEPOT Agent enrolment details for Head Office - Counter tablet"
        )
        assert "Site ID: SITE-123" in body
        assert "Bootstrap Key: KEY-ABC" in body
        assert "Download: https://homepot.cabera.com/downloads/app.exe" in body
        assert "Call when installed." in body
        assert "Setup steps:" in body
        assert "Downloads page: https://homepot.cabera.com/downloads" in body

    def test_subject_cannot_inject_newlines(self) -> None:
        """Newlines in site or device labels are collapsed in the subject."""
        subject, _ = build_bootstrap_enrolment_email(
            site_name="Head Office\nBcc: attacker@example.com",
            site_id="SITE-123",
            bootstrap_key="KEY-ABC",
            download_url="https://example.test/downloads/app.exe",
            dashboard_url="https://example.test",
            device_label="Tablet\r\nX-Injected: yes",
        )
        assert "\n" not in subject
        assert "\r" not in subject


class TestEmailService:
    """Tests for the SMTP transport wrapper."""

    def _configure(self, monkeypatch: Any, **overrides: Any) -> EmailSettings:
        values: dict[str, Any] = {
            "enabled": True,
            "smtp_host": "smtp.example.test",
            "smtp_port": 587,
            "smtp_username": "mailer@example.test",
            "smtp_password": "app-password",
            "smtp_from": "no-reply@example.test",
            "smtp_from_name": "HOMEPOT",
            "use_starttls": True,
            "use_ssl": False,
            "timeout_seconds": 5,
        }
        values.update(overrides)
        settings = EmailSettings(**values)
        monkeypatch.setattr(
            email_service,
            "get_settings",
            lambda: SimpleNamespace(email=settings),
        )
        return settings

    def test_sends_message_over_starttls_smtp(self, monkeypatch: Any) -> None:
        """Configured SMTP settings are used and message fields are populated."""
        self._configure(monkeypatch)
        sent = []

        class FakeSMTP:
            def __init__(self, host: str, port: int, timeout: int) -> None:
                self.host = host
                self.port = port
                self.timeout = timeout
                self.started_tls = False
                self.login_args: tuple[str, str] | None = None
                self.message: Any = None

            def __enter__(self) -> "FakeSMTP":
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def starttls(self) -> None:
                self.started_tls = True

            def login(self, username: str, password: str) -> None:
                self.login_args = (username, password)

            def send_message(self, message: Any) -> None:
                self.message = message
                sent.append(message)

        monkeypatch.setattr(email_service.smtplib, "SMTP", FakeSMTP)

        send_email(
            recipient="owner@example.com",
            subject="HOMEPOT Agent enrolment details",
            body="Site ID: SITE-123",
        )

        assert len(sent) == 1
        message = sent[0]
        assert message["To"] == "owner@example.com"
        assert message["From"] == "HOMEPOT <no-reply@example.test>"
        assert message["Subject"] == "HOMEPOT Agent enrolment details"
        assert "Site ID: SITE-123" in message.get_content()

    def test_requires_enabled_and_host_and_sender(self, monkeypatch: Any) -> None:
        """Incomplete SMTP configuration raises the not-configured error."""
        self._configure(monkeypatch, enabled=False)
        with pytest.raises(EmailNotConfiguredError):
            send_email(recipient="owner@example.com", subject="x", body="y")

        self._configure(monkeypatch, smtp_host="")
        with pytest.raises(EmailNotConfiguredError):
            send_email(recipient="owner@example.com", subject="x", body="y")

    def test_uses_ssl_when_configured(self, monkeypatch: Any) -> None:
        """use_ssl selects SMTP_SSL and skips STARTTLS."""
        self._configure(monkeypatch, use_ssl=True, use_starttls=True, smtp_port=465)
        used = []

        class FakeSSL:
            def __init__(self, host: str, port: int, timeout: int) -> None:
                used.append(("ssl", host, port, timeout))

            def __enter__(self) -> "FakeSSL":
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def starttls(self) -> None:
                raise AssertionError("STARTTLS should not run for SMTP_SSL")

            def login(self, username: str, password: str) -> None:
                return None

            def send_message(self, message: Any) -> None:
                return None

        monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", FakeSSL)
        monkeypatch.setattr(
            email_service.smtplib,
            "SMTP",
            lambda *args, **kwargs: pytest.fail("SMTP should not be used with SSL"),
        )

        send_email(recipient="owner@example.com", subject="x", body="y")
        assert used == [("ssl", "smtp.example.test", 465, 5)]

    def test_wraps_smtp_errors_without_logging_body(
        self, monkeypatch: Any, caplog: Any
    ) -> None:
        """Delivery failures become EmailDeliveryError and do not log the secret body."""
        self._configure(monkeypatch)

        class FailingSMTP:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def __enter__(self) -> "FailingSMTP":
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def starttls(self) -> None:
                return None

            def login(self, username: str, password: str) -> None:
                return None

            def send_message(self, message: Any) -> None:
                raise smtplib.SMTPException("rejected")

        monkeypatch.setattr(email_service.smtplib, "SMTP", FailingSMTP)
        with caplog.at_level("ERROR"):
            with pytest.raises(EmailDeliveryError):
                send_email(
                    recipient="owner@example.com",
                    subject="subject",
                    body="Bootstrap Key: SUPER-SECRET",
                )
        assert "SUPER-SECRET" not in caplog.text


def test_email_settings_env_override_reaches_settings(monkeypatch: Any) -> None:
    """EMAIL__* environment variables populate Settings().email."""
    monkeypatch.setenv("EMAIL__ENABLED", "true")
    monkeypatch.setenv("EMAIL__SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("EMAIL__SMTP_PORT", "465")
    monkeypatch.setenv("EMAIL__SMTP_FROM", "no-reply@example.test")
    monkeypatch.setenv("EMAIL__USE_SSL", "true")
    monkeypatch.setenv("EMAIL__DASHBOARD_BASE_URL", "https://homepot.cabera.com")

    settings = Settings()

    assert settings.email.enabled is True
    assert settings.email.smtp_host == "smtp.example.test"
    assert settings.email.smtp_port == 465
    assert settings.email.smtp_from == "no-reply@example.test"
    assert settings.email.use_ssl is True
    assert settings.email.dashboard_base_url == "https://homepot.cabera.com"
