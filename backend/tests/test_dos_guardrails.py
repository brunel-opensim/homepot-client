"""Guardrails for lightweight DoS and resource-exhaustion protection."""

import asyncio
from datetime import datetime, timezone
import os
import tempfile
import time
from types import SimpleNamespace
from typing import Any, Generator
import uuid

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from homepot.app.auth_utils import create_access_token, hash_password
from homepot.app.middleware.request_limits import RequestSizeLimitMiddleware
from homepot.app.utils import sse_limits
from homepot.config import Settings, get_settings, reload_settings
import homepot.database
from homepot.models import Base, User


@pytest.fixture(autouse=True)
def file_db(monkeypatch: Any) -> Generator[None, None, None]:
    """Use a temporary file-backed DB for endpoint guard tests."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    db_url = f"sqlite:///{path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DATABASE__URL", db_url)
    monkeypatch.setenv("ENABLE_AGENT_SIMULATION", "true")
    reload_settings()

    if homepot.database._db_service is not None:
        try:
            asyncio.run(homepot.database._db_service.close())
        except Exception:
            pass
        homepot.database._db_service = None

    engine = create_engine(
        db_url, connect_args={"check_same_thread": False}, pool_pre_ping=True
    )
    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    monkeypatch.setattr(homepot.database, "sync_engine", engine)
    monkeypatch.setattr(homepot.database, "SessionLocal", session_local)

    yield

    engine.dispose()
    if os.path.exists(path):
        try:
            os.unlink(path)
        except OSError:
            pass


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    """Create a test client with application lifespan handlers."""
    from homepot.main import app

    with TestClient(app) as test_client:
        yield test_client


def _admin_headers() -> dict[str, str]:
    """Create an admin user and return its Bearer header."""
    email = f"dos-admin-{uuid.uuid4().hex}@test.local"
    db = homepot.database.SessionLocal()
    try:
        db.add(
            User(
                email=email,
                username=f"dos_admin_{uuid.uuid4().hex[:8]}",
                hashed_password=hash_password("pass"),
                is_admin=True,
                role="Admin",
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    finally:
        db.close()
    token = create_access_token({"sub": email, "is_admin": True})
    return {"Authorization": f"Bearer {token}"}


def _limited_app() -> FastAPI:
    """Build a small FastAPI app with the request-size middleware."""
    app = FastAPI()
    app.add_middleware(
        RequestSizeLimitMiddleware,
        default_max_bytes=64,
        suffix_limits={"/support-bundle": 256},
    )

    @app.post("/echo")
    async def echo(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.post("/devices/{device_id}/support-bundle")
    async def upload(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    return app


def test_api_resource_limit_defaults() -> None:
    """Resource-limit settings have conservative defaults."""
    settings = Settings()
    assert settings.api.max_request_body_bytes == 1024 * 1024
    assert settings.api.max_support_bundle_bytes == 25 * 1024 * 1024
    assert settings.api.support_bundle_retention_days == 30
    assert settings.api.max_sse_connections == 20


def test_request_size_middleware_rejects_declared_large_body() -> None:
    """A declared Content-Length above the limit gets HTTP 413."""
    response = TestClient(_limited_app()).post("/echo", content=b"x" * 65)

    assert response.status_code == 413
    assert "Request body too large" in response.json()["detail"]


@pytest.mark.asyncio
async def test_request_size_middleware_drains_moderate_oversize_body() -> None:
    """A moderately oversized declared body is consumed before sending 413."""
    messages: list[dict[str, Any]] = [
        {"type": "http.request", "body": b"x" * 6, "more_body": False}
    ]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return messages.pop(0)

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    async def app(scope: Any, receive: Any, send: Any) -> None:
        raise AssertionError("oversized request must not reach the app")

    middleware = RequestSizeLimitMiddleware(app, default_max_bytes=4)
    await middleware(
        {"type": "http", "path": "/x", "headers": [(b"content-length", b"6")]},
        receive,
        send,
    )

    assert messages == []
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 413


def test_request_size_middleware_rejects_chunked_large_body() -> None:
    """A streaming/chunked body above the limit is still rejected."""

    def chunks() -> Generator[bytes, None, None]:
        yield b"x" * 40
        yield b"x" * 30

    response = TestClient(_limited_app()).post(
        "/echo",
        content=chunks(),
        headers={"Content-Type": "application/octet-stream"},
    )

    assert response.status_code == 413


def test_request_size_middleware_uses_support_bundle_allowance() -> None:
    """Support-bundle uploads use their larger configured allowance."""
    client = TestClient(_limited_app())
    assert (
        client.post("/devices/dev-1/support-bundle", content=b"x" * 200).status_code
        == 200
    )
    assert (
        client.post("/devices/dev-1/support-bundle", content=b"x" * 300).status_code
        == 413
    )


def test_stress_test_requires_admin_and_is_production_disabled(
    client: TestClient, monkeypatch: Any
) -> None:
    """Stress test is auth-gated, simulation-gated, and input-bounded."""
    unauth = client.post("/api/v1/health/stress-test")
    assert unauth.status_code == 401

    headers = _admin_headers()
    monkeypatch.setattr(get_settings(), "enable_agent_simulation", False)
    disabled = client.post("/api/v1/health/stress-test", headers=headers)
    assert disabled.status_code == 404

    monkeypatch.setattr(get_settings(), "enable_agent_simulation", True)
    too_long = client.post("/api/v1/health/stress-test?duration=61", headers=headers)
    assert too_long.status_code == 422
    too_much_memory = client.post(
        "/api/v1/health/stress-test?memory_mb=1025", headers=headers
    )
    assert too_much_memory.status_code == 422


def test_testing_simulator_requires_admin_and_is_enabled_only_in_simulation(
    client: TestClient, monkeypatch: Any
) -> None:
    """Debug simulator routes are admin-only and hidden when simulation is off."""
    path = "/api/v1/testing/simulate/device/dev-1/metrics"
    assert client.post(path).status_code == 401

    headers = _admin_headers()
    monkeypatch.setattr(get_settings(), "enable_agent_simulation", False)
    assert client.post(path, headers=headers).status_code == 404


def test_client_control_requires_authentication(client: TestClient) -> None:
    """Client status/control routes are no longer public."""
    assert client.get("/api/v1/client/status").status_code == 401
    assert client.post("/api/v1/client/connect").status_code == 401
    assert client.post("/api/v1/client/disconnect").status_code == 401


def test_ai_query_request_fields_are_bounded() -> None:
    """Oversized AI prompts, history, and messages fail validation."""
    from homepot.app.api.API_v1.Endpoints.AIEndpoint import AIQueryRequest

    AIQueryRequest(query="ok")
    with pytest.raises(ValidationError):
        AIQueryRequest(query="x" * 4001)
    with pytest.raises(ValidationError):
        AIQueryRequest(
            query="ok",
            history=[{"role": "user", "content": "x" * 4001}],
        )
    with pytest.raises(ValidationError):
        AIQueryRequest(
            query="ok",
            history=[{"role": "user", "content": "ok"}] * 51,
        )


def test_ai_query_endpoint_rejects_oversized_payload(client: TestClient) -> None:
    """The HTTP route rejects oversized AI prompts before generation."""
    response = client.post(
        "/api/v1/ai/query",
        json={"query": "x" * 4001},
        headers=_admin_headers(),
    )
    assert response.status_code == 422


def test_bootstrap_provision_is_rate_limited(client: TestClient) -> None:
    """Bootstrap provisioning has a per-minute rate cap."""
    payload = {
        "site_id": "missing-site",
        "bootstrap_key": "not-the-key",
        "device_name": "Rate Limit Device",
    }
    statuses = [
        client.post("/api/v1/devices/bootstrap-provision", json=payload).status_code
        for _ in range(11)
    ]
    assert statuses[:10] == [404] * 10
    assert statuses[-1] == 429


def test_sse_slot_limiter_caps_and_releases(monkeypatch: Any) -> None:
    """SSE stream slots are capped and released back to the pool."""
    monkeypatch.setattr(
        sse_limits,
        "get_settings",
        lambda: SimpleNamespace(api=SimpleNamespace(max_sse_connections=2)),
    )
    sse_limits.reset_sse_limiter()
    try:
        assert sse_limits.try_acquire_sse_slot() is True
        assert sse_limits.try_acquire_sse_slot() is True
        assert sse_limits.try_acquire_sse_slot() is False
        sse_limits.release_sse_slot()
        assert sse_limits.try_acquire_sse_slot() is True
    finally:
        sse_limits.reset_sse_limiter()


def test_support_bundle_prune_removes_expired_files(
    monkeypatch: Any, tmp_path: Any
) -> None:
    """Expired support bundles are pruned while recent files are kept."""
    from homepot.app.api.API_v1.Endpoints import SupportBundleEndpoint as bundles

    monkeypatch.setattr(bundles, "_BUNDLE_DIR", str(tmp_path))
    old_bundle = tmp_path / "old.zip"
    new_bundle = tmp_path / "new.zip"
    other_file = tmp_path / "keep.txt"
    old_bundle.write_bytes(b"old")
    new_bundle.write_bytes(b"new")
    other_file.write_text("keep")
    old_time = time.time() - 31 * 24 * 60 * 60
    os.utime(old_bundle, (old_time, old_time))

    bundles._prune_expired_bundles()

    assert not old_bundle.exists()
    assert new_bundle.exists()
    assert other_file.exists()
