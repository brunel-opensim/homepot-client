"""Pydantic schemas for agent registration, heartbeat, and telemetry APIs."""

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    """Return current UTC timestamp for default schema values."""
    return datetime.now(timezone.utc)


class AgentRegisterRequest(BaseModel):
    """Request schema for registering or updating a device agent."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    mac_address: Optional[str] = Field(
        None, description="MAC address of the primary network interface"
    )
    os_details: Optional[str] = Field(
        None, description="Operating system name and version"
    )
    hostname: Optional[str] = Field(None, description="Device hostname")
    local_ip: Optional[str] = Field(None, description="Local network IP address")
    wan_ip: Optional[str] = Field(None, description="Public/WAN IP address")
    firmware_version: Optional[str] = Field(
        None, description="Device firmware version string"
    )
    peripherals: Optional[dict] = Field(
        None, description="Detailed dictionary of attached peripherals like printers"
    )
    site_id: Optional[str] = Field(
        None, description="Business site ID (required when creating a new device)"
    )
    device_name: Optional[str] = Field(
        None, description="Human-friendly device name for new records"
    )
    device_type: str = Field(
        default="pos_terminal", description="Device type for new records"
    )
    device_source: Optional[str] = Field(
        None,
        description="Source identifier for the device — 'physical', 'emulator', or 'simulation'",
    )
    hardware: Optional[dict] = Field(
        None, description="Hardware inventory (CPU, RAM, arch, processor)"
    )
    agent_version: Optional[str] = Field(
        None,
        description="Version of the User App / agent running on the device (e.g. '0.3.13')",
    )

    device_token: Optional[str] = Field(
        None,
        description=(
            "Push-registration token (FCM/APNs/WNS) reported during DNA "
            "registration. Distinct from the legacy provisioning alias."
        ),
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "mac_address": "00:11:22:33:44:55",
                "os_details": "Windows 11 Pro",
                "local_ip": "192.168.1.20",
                "wan_ip": "203.0.113.10",
                "firmware_version": "2.4.1",
                "site_id": "site-001",
                "device_name": "Front Desk POS 1",
                "device_type": "pos_terminal",
            }
        }
    )


class AgentHeartbeatRequest(BaseModel):
    """Request schema for device heartbeat updates."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    timestamp: datetime = Field(
        default_factory=utc_now, description="Heartbeat timestamp in UTC"
    )
    online: bool = Field(
        default=True,
        description=(
            "Whether the device is online. A graceful shutdown sends "
            "online=false so the backend can mark the device OFFLINE immediately."
        ),
    )
    agent_uptime_seconds: Optional[int] = Field(
        default=None,
        ge=0,
        description="Seconds since the agent process started (for crash detection)",
    )
    agent_restart_count: Optional[int] = Field(
        default=None,
        ge=0,
        description="Number of times the agent has restarted since boot",
    )
    task_health: Optional[dict] = Field(
        default=None,
        description="Per-task health status (task name -> healthy bool)",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "timestamp": "2026-03-31T10:45:00Z",
                "online": True,
            }
        }
    )


class AgentTelemetryRequest(BaseModel):
    """Request schema for device telemetry metrics."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    cpu_usage: float = Field(..., ge=0, le=100, description="CPU usage percentage")
    memory_usage: float = Field(
        ..., ge=0, le=100, description="Memory usage percentage"
    )
    disk_usage: float = Field(..., ge=0, le=100, description="Disk usage percentage")
    disk_io_bytes_s: Optional[float] = Field(
        default=None,
        ge=0,
        description=(
            "Combined disk read/write throughput in bytes per second since "
            "the previous telemetry read"
        ),
    )
    network_latency_ms: Optional[float] = Field(
        default=None, ge=0, description="Network latency in milliseconds"
    )
    network_download_bytes_s: Optional[float] = Field(
        default=None,
        ge=0,
        description="Network download throughput in bytes per second",
    )
    network_upload_bytes_s: Optional[float] = Field(
        default=None,
        ge=0,
        description="Network upload throughput in bytes per second",
    )
    active_connections: Optional[int] = Field(
        default=None,
        ge=0,
        description="Active inet connection count",
    )
    wifi_signal_dbm: Optional[float] = Field(
        default=None,
        description="Wi-Fi received signal strength in dBm (negative)",
    )
    wifi_link_rate_mbps: Optional[float] = Field(
        default=None,
        ge=0,
        description="Wi-Fi negotiated link rate in Mbps",
    )
    battery_percent: Optional[float] = Field(
        default=None,
        ge=0,
        le=100,
        description="Battery charge percentage",
    )
    battery_charging: Optional[bool] = Field(
        default=None,
        description="Whether the battery is currently charging",
    )
    battery_soh_percent: Optional[float] = Field(
        default=None,
        ge=0,
        le=100,
        description=(
            "Battery state-of-health as a percentage "
            "(FullChargeCapacity / DesignCapacity)"
        ),
    )
    battery_cycle_count: Optional[int] = Field(
        default=None,
        ge=0,
        description="Battery full charge/discharge cycle count",
    )
    cpu_temp_c: Optional[float] = Field(
        default=None,
        description="CPU temperature in Celsius",
    )
    system_temp_c: Optional[float] = Field(
        default=None,
        description="System/ambient temperature in Celsius",
    )
    gpu_temp_c: Optional[float] = Field(
        default=None,
        description="GPU temperature in Celsius",
    )
    cpu_speed_mhz: Optional[float] = Field(
        default=None,
        ge=0,
        description="Current CPU clock speed in MHz",
    )
    cpu_speed_max_mhz: Optional[float] = Field(
        default=None,
        ge=0,
        description="Maximum (nominal) CPU clock speed in MHz",
    )
    av_status: Optional[str] = Field(
        default=None,
        description="Antivirus state: yes, no, none, or unknown",
    )
    av_real_time_protection: Optional[str] = Field(
        default=None,
        description="Real-time protection state: yes, no, or unknown",
    )
    av_definitions_age_days: Optional[int] = Field(
        default=None,
        ge=0,
        description="Age of the antivirus signature database in whole days",
    )
    active_threat_count: Optional[int] = Field(
        default=None,
        ge=0,
        description="Current active threats reported by the antivirus engine",
    )
    firewall_status: Optional[str] = Field(
        default=None,
        description="Firewall state: yes, no, or unknown",
    )
    agent_file_integrity: Optional[str] = Field(
        default=None,
        description="Agent file integrity state: match, mismatch, or unknown",
    )
    agent_file_integrity_digest: Optional[str] = Field(
        default=None,
        max_length=64,
        description="SHA-256 hex digest of the agent's own files",
    )
    agent_file_integrity_scope: Optional[str] = Field(
        default=None,
        max_length=16,
        description="What the digest covers: source or frozen",
    )
    agent_file_integrity_file_count: Optional[int] = Field(
        default=None,
        ge=0,
        description="Number of files covered by the agent integrity digest",
    )
    os_security_update_age_days: Optional[int] = Field(
        default=None,
        ge=0,
        description="Age of the newest installed OS security update in whole days",
    )
    disk_encryption_status: Optional[str] = Field(
        default=None,
        description="Disk encryption state: yes, no, partial, or unknown",
    )
    secure_boot_status: Optional[str] = Field(
        default=None, description="Secure Boot state: yes, no, or unknown"
    )
    pending_reboot: Optional[str] = Field(
        default=None, description="Pending reboot state: yes, no, or unknown"
    )
    pending_update_count: Optional[int] = Field(
        default=None, ge=0, description="Number of pending OS updates"
    )
    app_service_status: Optional[str] = Field(
        default=None,
        description="Monitored service state: running, stopped, or unknown",
    )
    app_service_name: Optional[str] = Field(
        default=None, description="Name of the monitored service, if configured"
    )
    clock_skew_seconds: Optional[int] = Field(
        default=None, description="Agent clock skew in seconds relative to the backend"
    )
    wifi_band: Optional[str] = Field(default=None, description="Wi-Fi band in use")
    wifi_channel: Optional[int] = Field(
        default=None, ge=0, description="Wi-Fi channel in use"
    )
    network_interface_errors: Optional[int] = Field(
        default=None, ge=0, description="Summed network interface errors"
    )
    packet_loss_percent: Optional[float] = Field(
        default=None, ge=0, le=100, description="Packet loss percentage"
    )
    network_quality_status: Optional[str] = Field(
        default=None, description="Network quality: good, fair, poor, or unknown"
    )
    smart_disk_status: Optional[str] = Field(
        default=None,
        description="SMART disk health: healthy, warning, failing, or unknown",
    )
    thermal_throttling: Optional[str] = Field(
        default=None, description="Thermal throttling state: yes, no, or unknown"
    )
    uptime_seconds: Optional[int] = Field(
        default=None, ge=0, description="System uptime in seconds"
    )
    collection_interval_seconds: Optional[int] = Field(
        default=None,
        ge=1,
        description="Configured collection interval between telemetry samples",
    )
    timestamp: datetime = Field(
        default_factory=utc_now, description="Telemetry timestamp in UTC"
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "cpu_usage": 23.5,
                "memory_usage": 61.0,
                "disk_usage": 48.3,
                "network_latency_ms": 8.4,
                "uptime_seconds": 3600,
                "collection_interval_seconds": 5,
                "timestamp": "2026-03-31T10:50:00Z",
            }
        }
    )


class AgentLogRequest(BaseModel):
    """Request schema for device log reporting."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    level: str = Field(
        default="info",
        description="Log level: info, warning, error, critical",
    )
    message: str = Field(..., min_length=1, description="Human-readable log message")
    category: str = Field(
        default="device", description="Log category (e.g. device, payment, network)"
    )
    timestamp: datetime = Field(
        default_factory=utc_now, description="Log timestamp in UTC"
    )
    context: Optional[dict] = Field(
        default=None, description="Additional structured context data"
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "level": "info",
                "message": "Heartbeat acknowledged by HOMEPOT backend",
                "category": "device",
                "timestamp": "2026-03-31T10:45:00Z",
            }
        }
    )


class AgentPostureRequest(BaseModel):
    """Request schema for device security-posture reporting."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    level: str = Field(default="info", description="Posture level: info or warning")
    message: Optional[str] = Field(
        default=None, description="Human-readable posture summary"
    )
    timestamp: datetime = Field(
        default_factory=utc_now, description="Report timestamp in UTC"
    )
    context: Optional[dict] = Field(default=None, description="Full posture dictionary")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "level": "info",
                "message": "Security check: antivirus enabled ...",
                "context": {"av_status": "yes", "active_threat_count": 0},
            }
        }
    )


class AgentAuditRequest(BaseModel):
    """Request schema for device audit event reporting."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    event_type: str = Field(
        ..., min_length=1, description="Audit event type (e.g. agent_started)"
    )
    description: str = Field(
        ..., min_length=1, description="Human-readable event description"
    )
    timestamp: datetime = Field(
        default_factory=utc_now, description="Event timestamp in UTC"
    )
    metadata: Optional[dict] = Field(
        default=None, description="Additional structured event context"
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "event_type": "health_check_performed",
                "description": "Routine health check completed (cpu, memory, disk, network)",
                "timestamp": "2026-03-31T10:50:00Z",
            }
        }
    )


class AgentAlertRequest(BaseModel):
    """Request schema for device alert reporting."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    title: str = Field(..., min_length=1, description="Short alert title")
    description: Optional[str] = Field(
        default=None, description="Detailed alert description"
    )
    severity: str = Field(
        default="warning",
        description="Alert severity: critical, high, medium, low, info, warning, error",
    )
    category: str = Field(
        default="network",
        description="Alert category: hardware, network, software, security",
    )
    timestamp: datetime = Field(
        default_factory=utc_now, description="Alert timestamp in UTC"
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "title": "High Latency: 612ms",
                "description": "Network latency exceeded 200ms threshold",
                "severity": "critical",
                "category": "network",
                "timestamp": "2026-03-31T10:55:00Z",
            }
        }
    )


class AgentJobRequest(BaseModel):
    """Request schema for device job reporting."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    action: str = Field(
        ...,
        min_length=1,
        description="Job action name (e.g. Update POS payment config)",
    )
    description: Optional[str] = Field(
        default=None, description="Human-readable job description"
    )
    priority: str = Field(
        default="normal", description="Job priority: low, normal, high, critical"
    )
    payload: Optional[dict] = Field(
        default=None, description="Job-specific payload data"
    )
    timestamp: datetime = Field(
        default_factory=utc_now, description="Event timestamp in UTC"
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "action": "Update POS payment config",
                "description": "Automated background task: Update POS payment config",
                "priority": "normal",
                "timestamp": "2026-03-31T10:55:00Z",
            }
        }
    )


class AgentJobUpdateRequest(BaseModel):
    """Request schema for updating a device job's status."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    status: str = Field(
        ...,
        min_length=1,
        description="New job status: completed, failed, running",
    )
    result: Optional[dict] = Field(
        default=None, description="Execution result for completed jobs"
    )
    error_message: Optional[str] = Field(
        default=None, description="Error message for failed jobs"
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "status": "completed",
                "result": {"message": "Job executed successfully", "exit_code": 0},
            }
        }
    )


class AgentConfigHistoryRequest(BaseModel):
    """Request schema for recording a completed push command in Push History."""

    device_id: str = Field(..., min_length=1, description="Unique device identifier")
    action: str = Field(
        ..., min_length=1, description="Executed action (device command type)"
    )
    parameter_name: str = Field(
        ..., min_length=1, description="Configuration parameter or command label"
    )
    old_value: Optional[dict] = Field(
        default=None, description="Previous configuration value"
    )
    new_value: Optional[dict] = Field(
        default=None, description="Applied configuration / execution result"
    )
    success: bool = Field(
        default=True, description="Whether the push command completed successfully"
    )
    change_reason: Optional[str] = Field(
        default=None, description="Human-readable reason for the change"
    )
    timestamp: datetime = Field(
        default_factory=utc_now, description="Event timestamp in UTC"
    )
    performance_before: Optional[dict] = Field(
        default=None,
        description="Device health/performance metrics captured before the change",
    )
    performance_after: Optional[dict] = Field(
        default=None,
        description="Device health/performance metrics captured after the change",
    )
    was_rolled_back: bool = Field(
        default=False, description="Whether the change was subsequently rolled back"
    )
    rollback_reason: Optional[str] = Field(
        default=None, description="Reason the change had to be rolled back"
    )
    rollback_success: Optional[bool] = Field(
        default=None, description="Whether the rollback completed successfully"
    )
    rollback_performance: Optional[dict] = Field(
        default=None,
        description="Device health/performance metrics captured after rollback",
    )
    rolled_back_at: Optional[datetime] = Field(
        default=None, description="When the rollback was applied (UTC)"
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "physical-pos-001",
                "action": "update_config",
                "parameter_name": "push_command:APPLY_CONFIG",
                "new_value": {"command": "APPLY_CONFIG", "version": "2.1.0"},
                "success": True,
                "performance_before": {"response_time_ms": 45},
                "performance_after": {"response_time_ms": 40},
                "change_reason": "Push command APPLY_CONFIG executed",
            }
        }
    )
