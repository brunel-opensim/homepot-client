"""Configuration management for HOMEPOT Client.

This module provides configuration loading from environment variables
and settings files using Pydantic Settings.
"""

from typing import Any, List, Optional, Union

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from homepot import __version__


class DatabaseSettings(BaseSettings):
    """Database configuration settings."""

    url: str = Field(
        default="postgresql://homepot_user:homepot_dev_password@localhost:5432/homepot_db",
        description="Database URL (PostgreSQL)",
    )
    echo_sql: bool = Field(default=False, description="Enable SQL query logging")
    pool_size: int = Field(default=15, description="Database connection pool size")
    max_overflow: int = Field(
        default=25, description="Maximum connection pool overflow"
    )
    api_request_log_retention_days: int = Field(
        default=7,
        description=(
            "Days to retain rows in api_request_logs before the periodic "
            "background cleanup deletes them. Set to 0 to disable trimming."
        ),
    )
    error_log_retention_days: int = Field(
        default=3,
        description=(
            "Days to retain rows in error_logs before the periodic background "
            "cleanup deletes them. Set to 0 to disable trimming. error_logs "
            "stores device status reports (every 30s) and is high-volume; the "
            "User App only surfaces the latest few entries."
        ),
    )
    pool_timeout: int = Field(
        default=60,
        description="Seconds to wait for a pooled connection before timing out",
    )
    pool_recycle: int = Field(
        default=300,
        description=(
            "Seconds before a pooled connection is recycled. A non-negative "
            "value defends against connections silently closed by PostgreSQL "
            "or an intermediate proxy (e.g. SSL drops) being handed out stale."
        ),
    )
    device_metrics_retention_days: int = Field(
        default=30,
        description=(
            "Days to retain rows in device_metrics before the periodic "
            "background cleanup deletes them. Set to 0 to disable trimming. "
            "Raw per-device telemetry is high-volume; trim or aggregate older "
            "rows to keep the table and its indexes healthy."
        ),
    )
    ai_plan_retention_days: int = Field(
        default=90,
        description=(
            "Days to retain AI action plans before the periodic background "
            "cleanup soft-archives them (archived_at set). Archived plans are "
            "hidden from the default list/summary but retained for reliability "
            "metrics and audit. Set to 0 to disable archiving."
        ),
    )

    kpi_share_token: Optional[str] = Field(
        default=None,
        description=(
            "Optional bearer token for anonymous KPI export access. When set, "
            "requests to /kpi/export with ?share_token=<token> bypass login "
            "and return the anonymized export. Set to None to disable."
        ),
    )

    #: How often (seconds) the periodic cleanup loops run. Kept here so the
    #: cadence is visible and tunable rather than a magic constant in
    #: ``app/maintenance.py``.
    api_request_log_retention_interval_seconds: int = Field(
        default=6 * 60 * 60,
        description="Seconds between api_request_logs trim passes",
    )
    error_log_retention_interval_seconds: int = Field(
        default=6 * 60 * 60,
        description="Seconds between error_logs trim passes",
    )
    anomaly_scan_retention_days: int = Field(
        default=30,
        description=(
            "Days to retain rows in anomaly_scans before the periodic "
            "background cleanup deletes them. Set to 0 to disable trimming. "
            "Anomaly scans run every 5 minutes per active device."
        ),
    )
    anomaly_scan_retention_interval_seconds: int = Field(
        default=6 * 60 * 60,
        description="Seconds between anomaly_scans trim passes",
    )

    device_metrics_retention_interval_seconds: int = Field(
        default=6 * 60 * 60,
        description="Seconds between device_metrics trim passes",
    )
    ai_plan_retention_interval_seconds: int = Field(
        default=24 * 60 * 60,
        description="Seconds between AI action-plan archive passes",
    )


class AuthSettings(BaseSettings):
    """Authentication configuration settings."""

    secret_key: str = Field(
        default="homepot-dev-secret-change-in-production",
        description="Secret key for JWT token generation",
    )
    algorithm: str = Field(default="HS256", description="JWT algorithm")
    api_key_header: str = Field(
        default="X-API-Key", description="Header name for API key authentication"
    )


class RedisSettings(BaseSettings):
    """Redis configuration for job queues and caching."""

    url: str = Field(
        default="redis://localhost:6379/0", description="Redis connection URL"
    )
    max_connections: int = Field(default=10, description="Maximum Redis connections")
    socket_timeout: int = Field(
        default=30, description="Redis socket timeout in seconds"
    )


class PushNotificationSettings(BaseSettings):
    """Push notification configuration."""

    enabled: bool = Field(default=True, description="Enable push notifications")
    default_ttl: int = Field(
        default=300, description="Default TTL for push notifications in seconds"
    )
    max_payload_size: int = Field(
        default=4096, description="Maximum push notification payload size in bytes"
    )
    collapse_key_prefix: str = Field(
        default="homepot", description="Prefix for push notification collapse keys"
    )

    # Web Push (VAPID) Configuration
    vapid_private_key: Optional[str] = Field(
        default=None, description="VAPID private key for Web Push"
    )
    vapid_public_key: Optional[str] = Field(
        default=None, description="VAPID public key for Web Push"
    )
    vapid_subject: Optional[str] = Field(
        default=None, description="VAPID subject (mailto or URL)"
    )

    # FCM (Firebase Cloud Messaging) Configuration
    fcm_service_account_path: Optional[str] = Field(
        default=None,
        description="Path to the FCM service account JSON file",
    )
    fcm_project_id: Optional[str] = Field(
        default=None,
        description="Firebase project ID for FCM HTTP v1 requests",
    )

    # WNS (Windows) Configuration
    wns_package_sid: Optional[str] = Field(
        default=None, description="Windows Package SID"
    )
    wns_client_secret: Optional[str] = Field(
        default=None, description="WNS Client Secret"
    )


class EmailSettings(BaseSettings):
    """SMTP configuration for outbound onboarding emails."""

    enabled: bool = Field(default=False, description="Enable outbound email delivery")
    smtp_host: Optional[str] = Field(default=None, description="SMTP server hostname")
    smtp_port: int = Field(default=587, ge=1, le=65535, description="SMTP server port")
    smtp_username: Optional[str] = Field(
        default=None, description="SMTP authentication username"
    )
    smtp_password: Optional[str] = Field(
        default=None, description="SMTP authentication password"
    )
    smtp_from: Optional[str] = Field(
        default=None,
        description="Sender email address (falls back to smtp_username when unset)",
    )
    smtp_from_name: str = Field(
        default="HOMEPOT", description="Display name for the sender address"
    )
    use_starttls: bool = Field(
        default=True,
        description="Upgrade a plaintext SMTP connection with STARTTLS",
    )
    use_ssl: bool = Field(
        default=False,
        description="Use SMTP over SSL (typically port 465)",
    )
    timeout_seconds: int = Field(
        default=10,
        ge=1,
        le=60,
        description="SMTP connection timeout in seconds",
    )
    dashboard_base_url: Optional[str] = Field(
        default=None,
        description=(
            "Public dashboard origin used in email download links. When unset, "
            "the origin of the incoming request is used."
        ),
    )


class DeviceSettings(BaseSettings):
    """Device management configuration."""

    health_check_interval: int = Field(
        default=60, description="Health check interval in seconds"
    )
    health_check_timeout: int = Field(
        default=10, description="Health check timeout in seconds"
    )
    device_offline_threshold: int = Field(
        default=300, description="Seconds before marking device as offline"
    )
    device_reconnecting_after_seconds: int = Field(
        default=60,
        description="Seconds of missed heartbeats before a device is shown as connecting",
    )
    max_concurrent_jobs: int = Field(
        default=10, description="Maximum concurrent jobs per device"
    )
    crash_restart_window_seconds: int = Field(
        default=300,
        description=(
            "When an agent comes back after a restart, an outage shorter than "
            "this is recorded as an agent crash, longer as a power loss"
        ),
    )
    pulse_busy_above: int = Field(
        default=80,
        description="System pulse load score (0-100) above this is shown as busy",
    )
    pulse_working_above: int = Field(
        default=20,
        description="System pulse load score (0-100) above this is shown as working",
    )


class ApiSettings(BaseSettings):
    """Paging limits shared by the list endpoints (logs, jobs, alerts, ...)."""

    default_page_size: int = Field(
        default=50,
        ge=1,
        description="Rows returned when a list request sets no limit",
    )
    max_page_size: int = Field(
        default=200,
        ge=1,
        description=(
            "Largest limit a list request may ask for. Keep the frontend's "
            "VITE_DEVICE_HISTORY_MAX_LIMIT at or below this value."
        ),
    )
    max_request_body_bytes: int = Field(
        default=1024 * 1024,
        ge=1024,
        description=(
            "Maximum HTTP request body size in bytes. Requests above this "
            "limit are rejected with HTTP 413 before route handling."
        ),
    )
    max_support_bundle_bytes: int = Field(
        default=25 * 1024 * 1024,
        ge=1024,
        description="Maximum allowed support-bundle upload size in bytes.",
    )
    support_bundle_retention_days: int = Field(
        default=30,
        ge=1,
        description="Days to retain uploaded support bundles before pruning.",
    )
    max_sse_connections: int = Field(
        default=20,
        ge=1,
        description=(
            "Maximum concurrent server-sent-event streams per API process. "
            "Streams beyond this limit receive HTTP 503 with Retry-After."
        ),
    )

    @model_validator(mode="after")
    def _default_within_max(self) -> "ApiSettings":
        """Reject a default page size larger than the maximum."""
        if self.default_page_size > self.max_page_size:
            raise ValueError(
                "API__DEFAULT_PAGE_SIZE must not be larger than API__MAX_PAGE_SIZE"
            )
        return self


class WebSocketSettings(BaseSettings):
    """WebSocket configuration for real-time communication."""

    enabled: bool = Field(default=True, description="Enable WebSocket endpoints")
    ping_interval: int = Field(
        default=20, description="WebSocket ping interval in seconds"
    )
    ping_timeout: int = Field(
        default=10, description="WebSocket ping timeout in seconds"
    )
    max_connections: int = Field(
        default=100, description="Maximum concurrent WebSocket connections"
    )


class LoggingSettings(BaseSettings):
    """Logging configuration."""

    level: str = Field(
        default="INFO", description="Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)"
    )
    format: str = Field(
        default="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        description="Log format string",
    )
    file_path: Optional[str] = Field(
        default=None, description="Log file path (None for stdout only)"
    )
    max_size_mb: int = Field(default=10, description="Maximum log file size in MB")
    backup_count: int = Field(
        default=5, description="Number of log file backups to keep"
    )


class CorsSettings(BaseSettings):
    """CORS configuration — read from CORS_ORIGINS env var or use defaults."""

    cors_origins: Union[List[str], str] = Field(
        default=[
            "http://localhost:5173",
            "http://localhost:5174",
            "http://localhost:3000",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:5174",
            # Capacitor WebViews serve bundled apps from localhost. Android
            # uses https://localhost by default; keep http and iOS schemes too.
            "https://localhost",
            "http://localhost",
            "capacitor://localhost",
        ],
        description="Allowed CORS origins (comma-separated string or JSON list)",
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> Any:
        """Parse CORS origins from string or list."""
        if isinstance(v, str) and not v.startswith("["):
            return [origin.strip() for origin in v.split(",")]
        return v


class BackgroundJobsSettings(BaseSettings):
    """Cadence and threshold settings for the API's background loops.

    These drive the periodic maintenance/expiry/escalation loops in
    ``homepot.main`` (legacy entrypoint, still exercised by the test suite) so
    their intervals are visible and tunable instead of inline literals.
    """

    command_expiry_ttl_seconds: int = Field(
        default=300,
        description="Seconds before a pending/sent command is expired as stale",
    )
    command_expiry_poll_interval_seconds: int = Field(
        default=60,
        description="Seconds between stale-command expiry passes",
    )
    intent_expiry_poll_interval_seconds: int = Field(
        default=120,
        description="Seconds between enrolment-intent expiry passes",
    )
    stale_device_poll_interval_seconds: int = Field(
        default=60,
        description="Seconds between stale-device offline detection passes",
    )
    offline_escalation_poll_interval_seconds: int = Field(
        default=300,
        description="Seconds between offline-escalation alert passes",
    )
    offline_escalation_warning_minutes: int = Field(
        default=5,
        description="Offline minutes before a warning escalation alert",
    )
    offline_escalation_high_minutes: int = Field(
        default=60,
        description="Offline minutes before a high escalation alert",
    )
    offline_escalation_critical_minutes: int = Field(
        default=1440,
        description="Offline minutes before a critical escalation alert",
    )


class Settings(BaseSettings):
    """Main application settings."""

    # Application info
    app_name: str = Field(default="HOMEPOT Client", description="Application name")
    app_version: str = Field(default=__version__, description="Application version")
    debug: bool = Field(default=False, description="Enable debug mode")
    cors: CorsSettings = Field(default_factory=CorsSettings)
    environment: str = Field(
        default="development",
        description="Environment (development, testing, production)",
    )
    enable_agent_simulation: bool = Field(
        default=True,
        description="Enable simulated device agents on startup (set False for dev server with real devices)",
    )
    dev_bootstrap_key: str = Field(
        default="homepot-dev-emulator-key",
        description="Well-known bootstrap key accepted for simulated/emulator devices (never in production)",
    )

    # Server configuration
    host: str = Field(default="0.0.0.0", description="Server host")  # nosec B104
    port: int = Field(default=8000, description="Server port")
    workers: int = Field(default=1, description="Number of worker processes")

    # Component settings
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    push: PushNotificationSettings = Field(default_factory=PushNotificationSettings)
    email: EmailSettings = Field(default_factory=EmailSettings)
    devices: DeviceSettings = Field(default_factory=DeviceSettings)
    websocket: WebSocketSettings = Field(default_factory=WebSocketSettings)
    api: ApiSettings = Field(default_factory=ApiSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    background_jobs: BackgroundJobsSettings = Field(
        default_factory=BackgroundJobsSettings
    )

    analytics_snapshot_interval_seconds: int = Field(
        default=300,
        ge=1,
        description="Smart data filter: store a full metrics snapshot this often",
    )
    analytics_change_threshold: float = Field(
        default=0.05,
        ge=0.0,
        le=1.0,
        description="Smart data filter: store a reading when it changes by this fraction",
    )

    model_config = SettingsConfigDict(
        # Load .env first, then .env.local for developer overrides.
        # .env.local is gitignored and allows demouser to override
        # secrets (e.g. API keys) without sudo access to .env.
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore",
    )


# Global settings instance
_settings: Optional[Settings] = None


def get_settings() -> Settings:
    """Get application settings singleton."""
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def resolve_page_limit(limit: Optional[int] = None) -> int:
    """Return a list-endpoint row limit from the ``api`` paging settings.

    ``None`` (no limit in the request) gives ``API__DEFAULT_PAGE_SIZE``; any
    other value is clamped to ``1..API__MAX_PAGE_SIZE``. Read at call time so
    ``reload_settings()`` and env overrides in tests take effect.
    """
    api = get_settings().api
    if limit is None:
        return api.default_page_size
    try:
        value = int(limit)
    except (TypeError, ValueError):
        return api.default_page_size
    return max(1, min(value, api.max_page_size))


def reload_settings() -> Settings:
    """Reload settings from environment/files."""
    global _settings
    _settings = Settings()
    return _settings


# Convenience functions for accessing specific settings
def get_database_url() -> str:
    """Get database URL."""
    return get_settings().database.url


def get_redis_url() -> str:
    """Get Redis URL."""
    return get_settings().redis.url


def is_debug() -> bool:
    """Check if debug mode is enabled."""
    return get_settings().debug


def get_secret_key() -> str:
    """Get JWT secret key."""
    return get_settings().auth.secret_key
