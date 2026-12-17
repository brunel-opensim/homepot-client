"""Tests for Capacitor WebView CORS origins."""

from typing import Any

from homepot.config import CorsSettings


def test_default_cors_origins_include_capacitor_webviews(
    monkeypatch: Any,
) -> None:
    """Android Capacitor serves the bundled app from https://localhost."""
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    settings = CorsSettings()
    origins = settings.cors_origins
    assert isinstance(origins, list)
    assert "https://localhost" in origins
    assert "http://localhost" in origins
    assert "capacitor://localhost" in origins


def test_cors_origins_env_overrides_defaults(monkeypatch: Any) -> None:
    """Deployed environments can set an explicit comma-separated allowlist."""
    monkeypatch.setenv(
        "CORS_ORIGINS",
        "https://homepot.cabera.com,https://localhost",
    )
    settings = CorsSettings()
    assert settings.cors_origins == [
        "https://homepot.cabera.com",
        "https://localhost",
    ]
