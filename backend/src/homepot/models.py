"""Database models for HOMEPOT Client.

This module defines SQLAlchemy models for the HOMEPOT system including
devices, jobs, users, and audit logs.
"""

from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Engine,
    Float,
    ForeignKey,
    Integer,
    Sequence,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, relationship, sessionmaker


def utc_now() -> datetime:
    """Return current UTC time using timezone-aware datetime.

    Replaces deprecated datetime.now(timezone.utc).replace(tzinfo=None) with datetime.now(timezone.utc).
    """
    return datetime.now(timezone.utc)


# Create declarative base for SQLAlchemy models using modern approach
class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models."""

    pass


class JobStatus(str, Enum):
    """Job status enumeration."""

    PENDING = "pending"
    QUEUED = "queued"
    SENT = "sent"
    ACKNOWLEDGED = "acknowledged"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobPriority(str, Enum):
    """Job priority enumeration."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class DeviceType(str, Enum):
    """Device type enumeration."""

    POS_TERMINAL = "pos_terminal"
    IOT_SENSOR = "iot_sensor"
    INDUSTRIAL_CONTROLLER = "industrial_controller"
    GATEWAY = "gateway"
    UNKNOWN = "unknown"


class DeviceStatus(str, Enum):
    """Device status enumeration.

    Deprecated: Use LifecycleState, ConnectivityState, and HealthState instead.
    """

    ONLINE = "online"
    OFFLINE = "offline"
    MAINTENANCE = "maintenance"
    ERROR = "error"
    UNPAIRED = "unpaired"
    UNKNOWN = "unknown"


class LifecycleState(str, Enum):
    """Device lifecycle state — the administrative management phase.

    ``retired`` was folded into ``unpaired``: both revoke credentials and hide
    the device, and permanent removal is provided by ``purge``.
    """

    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    UNPAIRED = "unpaired"


#: Lifecycle states that count as "paired" for analytics and performance
#: assessment. A paired device is still enrolled: it has a live credential and
#: can receive commands. ``unpaired`` devices are retained for audit/re-enrol
#: but are excluded from fleet metrics, as is any device that was purged
#: (purge deletes the row entirely).
#:
#: This is a derived predicate, not a stored lifecycle state. ``suspended`` is
#: paired (it is a reversible operational pause), while ``active`` is the
#: narrower "operational" state.
PAIRED_LIFECYCLE_STATES: tuple[str, ...] = (
    LifecycleState.PENDING.value,
    LifecycleState.ACTIVE.value,
    LifecycleState.SUSPENDED.value,
)


# ---------------------------------------------------------------------------
# Shared connectivity computation
# ---------------------------------------------------------------------------


def compute_connectivity(device: "Device") -> str:
    """Return online/offline/unknown based on heartbeat recency.

    A device that is not in the ``active`` lifecycle (pending, suspended,
    unpaired) is never online. A device explicitly marked OFFLINE (graceful
    shutdown heartbeat) is reported offline immediately. Otherwise the
    configured ``device_offline_threshold`` (default 300s) decides.

    Single source of truth shared by the Devices API and the AI context
    builder so the AI never disagrees with the Dashboard on online/offline.
    """
    from homepot.config import get_settings

    if device.lifecycle_state != LifecycleState.ACTIVE.value:
        return ConnectivityState.OFFLINE.value
    if device.status == DeviceStatus.OFFLINE.value:
        return ConnectivityState.OFFLINE.value
    if not device.last_heartbeat_at:
        return ConnectivityState.UNKNOWN.value
    heartbeat = device.last_heartbeat_at
    if heartbeat.tzinfo is None:
        heartbeat = heartbeat.replace(tzinfo=timezone.utc)
    delta = datetime.now(timezone.utc) - heartbeat
    threshold = get_settings().devices.device_offline_threshold
    return (
        ConnectivityState.ONLINE.value
        if delta.total_seconds() <= threshold
        else ConnectivityState.OFFLINE.value
    )


class SiteLifecycleState(str, Enum):
    """Site lifecycle state — the administrative management phase."""

    ACTIVE = "active"
    ARCHIVED = "archived"


class ConnectivityState(str, Enum):
    """Device connectivity — computed from authenticated heartbeat recency."""

    UNKNOWN = "unknown"
    ONLINE = "online"
    CONNECTING = "connecting"
    OFFLINE = "offline"


class HealthState(str, Enum):
    """Device health — aggregated from health checks, metrics and errors."""

    HEALTHY = "healthy"
    WARNING = "warning"
    ERROR = "error"
    MAINTENANCE = "maintenance"
    UNKNOWN = "unknown"


class EnrollmentMethod(str, Enum):
    """Enrollment method enumeration for devices."""

    PRE_PROVISIONED = "pre-provisioned"
    SELF_ENROLLED = "self-enrolled"
    EMULATED = "emulated"


class Provenance(str, Enum):
    """Evidence provenance class for telemetry and events.

    Per the KPI evaluation roadmap, every exported row must carry one of
    these classes so that real, controlled, and simulated evidence cannot
    be mixed silently:

    REAL       — produced by a physical pilot device or an authoritative
                 POS/application integration.
    CONTROLLED — produced by a deterministic emulator or injected fault
                 under a recorded test protocol.
    SIMULATED  — random or seeded demonstration data.

    The classification is derived from the device at write time and
    snapshotted onto the row, so historical rows never inherit a device's
    current classification.
    """

    REAL = "real"
    CONTROLLED = "controlled"
    SIMULATED = "simulated"


def derive_provenance(device: "Device | None") -> Provenance | None:
    """Derive the evidence provenance class for a device.

    Returns ``None`` when the device is not available so callers do not
    silently store a guessed classification.
    """
    if device is None:
        return None

    source = None
    if isinstance(device.config, dict):
        source = device.config.get("device_source")

    if source == "emulator":
        return Provenance.CONTROLLED
    if source == "simulation":
        return Provenance.SIMULATED
    if source == "physical":
        return Provenance.REAL
    if device.is_simulated:
        return Provenance.SIMULATED
    # Default fallback: if device_source is not explicitly set, we cannot
    # confirm physical origin. Return None (uncertain) instead of assuming REAL.
    return None


class EnrolmentIntentStatus(str, Enum):
    """Status of an enrolment intent."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CONSUMED = "consumed"
    EXPIRED = "expired"
    REVOKED = "revoked"


class CommandStatus(str, Enum):
    """Command status enumeration."""

    PENDING = "pending"
    SENT = "sent"
    COMPLETED = "completed"
    FAILED = "failed"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class Tenant(Base):
    """Tenant/Organisation model for multi-tenancy support."""

    __tablename__ = "tenants"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    slug = Column(String(50), unique=True, index=True, nullable=False)
    settings = Column(JSON, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    sites = relationship("Site", back_populates="tenant")
    memberships = relationship("TenantMembership", back_populates="tenant")
    enrolment_intents = relationship(
        "EnrolmentIntent",
        back_populates="tenant",
        foreign_keys="EnrolmentIntent.tenant_id",
    )


class TenantMembership(Base):
    """User membership in a tenant with a role."""

    __tablename__ = "tenant_memberships"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False)
    role = Column(
        String(50), default="member"
    )  # admin, manager, installer, viewer (site tiers)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    user = relationship("User", back_populates="tenant_memberships")
    tenant = relationship("Tenant", back_populates="memberships")


class SiteMembership(Base):
    """User membership in a site with a role."""

    __tablename__ = "site_memberships"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    site_id = Column(Integer, ForeignKey("sites.id"), nullable=False)
    role = Column(
        String(50), default="viewer"
    )  # admin, manager, installer, viewer (site tiers)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    user = relationship("User", back_populates="site_memberships")
    site = relationship("Site", back_populates="memberships")


class User(Base):
    """User model for authentication."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    email = Column(String(100), unique=True, index=True, nullable=False)
    full_name = Column(String(100), nullable=True)
    hashed_password = Column(String(255), nullable=False)
    api_key = Column(String(255), unique=True, index=True, nullable=True)
    role = Column(String(50), default="Client")
    is_active = Column(Boolean, default=True)
    is_admin = Column(Boolean, default=False)
    is_guest = Column(Boolean, default=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    jobs = relationship("Job", back_populates="created_by_user")
    tenant = relationship("Tenant", foreign_keys=[tenant_id])
    tenant_memberships = relationship("TenantMembership", back_populates="user")
    site_memberships = relationship("SiteMembership", back_populates="user")
    enrolment_intents = relationship(
        "EnrolmentIntent",
        back_populates="creator",
        foreign_keys="EnrolmentIntent.creator_id",
    )


class Site(Base):
    """Site model representing physical locations."""

    __tablename__ = "sites"

    id = Column(Integer, primary_key=True, index=True)
    site_id = Column(
        String(50), unique=True, index=True, nullable=False
    )  # e.g., "site-123"
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    location = Column(String(200), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True)
    is_active = Column(Boolean, default=True)
    is_monitored = Column(Boolean, default=False)
    lifecycle_state = Column(
        String(20), default=SiteLifecycleState.ACTIVE, nullable=False
    )
    bootstrap_key_hash = Column(String(255), nullable=True)
    bootstrap_key_enc = Column(String(1024), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    tenant = relationship("Tenant", back_populates="sites")
    devices = relationship("Device", back_populates="site")
    jobs = relationship("Job", back_populates="site")
    memberships = relationship("SiteMembership", back_populates="site")
    enrolment_intents = relationship("EnrolmentIntent", back_populates="site")


class EnrolmentIntent(Base):
    """A durable enrolment-intent record representing a pending device enrolment."""

    __tablename__ = "enrolment_intents"

    id = Column(Integer, primary_key=True, index=True)
    intent_id = Column(String(36), unique=True, index=True, nullable=False)
    site_id = Column(Integer, ForeignKey("sites.id"), nullable=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True)
    enrolment_method = Column(String(50), nullable=False)  # EnrollmentMethod enum
    expected_device_identity = Column(String(100), nullable=True)
    claim_token_hash = Column(String(255), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    consumed_at = Column(DateTime(timezone=True), nullable=True)
    creator_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    status = Column(String(20), default=EnrolmentIntentStatus.PENDING, nullable=False)
    idempotency_key = Column(String(100), unique=True, index=True, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    site = relationship("Site", back_populates="enrolment_intents")
    tenant = relationship("Tenant")
    creator = relationship("User", foreign_keys=[creator_id])


class LifecycleEpoch(Base):
    """A lifecycle epoch tracks a period in a device's operational life.

    An epoch begins when a device is claimed (pre-provisioned flow) and
    ends when the device is unpaired or retired.  Each claim creates a
    new epoch; subsequent state transitions (active, suspended, etc.)
    update the current epoch without ending it.
    """

    __tablename__ = "lifecycle_epochs"

    id = Column(Integer, primary_key=True, index=True)
    epoch_id = Column(String(36), unique=True, index=True, nullable=False)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False, index=True)
    site_id = Column(Integer, ForeignKey("sites.id"), nullable=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True)
    claimed_at = Column(DateTime(timezone=True), nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    claim_token_hash = Column(String(255), nullable=True)
    enrolment_method = Column(String(50), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    device = relationship(
        "Device",
        foreign_keys=[device_id],
        back_populates="lifecycle_epochs",
    )


class DeviceCredential(Base):
    """A single device API-credential version.

    Each time a device is issued a new API key a ``DeviceCredential``
    record is created.  The plaintext key is returned **only** at
    issuance or rotation; only the hash is persisted.
    """

    __tablename__ = "device_credentials"

    id = Column(Integer, primary_key=True, index=True)
    credential_id = Column(String(36), unique=True, index=True, nullable=False)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False, index=True)
    key_hash = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    rotated_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)

    # Relationships
    device = relationship("Device", back_populates="credentials")


class Device(Base):
    """Device model representing end-points and OT devices."""

    __tablename__ = "devices"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(String(100), unique=True, index=True, nullable=False)
    name = Column(String(100), nullable=False)
    device_type = Column(String(50), nullable=False)  # DeviceType enum
    device_role = Column(String(50), nullable=True)  # device_taxonomy role key
    os_family = Column(String(20), nullable=True)  # canonical OS family
    management_mode = Column(String(20), nullable=True)  # agent | inventory | network
    status = Column(
        String(20), default=DeviceStatus.UNKNOWN
    )  # DEPRECATED: use lifecycle_state, connectivity_state, health_state
    lifecycle_state = Column(String(20), default=LifecycleState.PENDING, nullable=False)
    health_state = Column(String(20), default=HealthState.UNKNOWN, nullable=True)
    site_id = Column(Integer, ForeignKey("sites.id"), nullable=False)
    enrollment_method = Column(String(50), nullable=True)  # EnrollmentMethod enum
    enrollment_token = Column(String(255), nullable=True)

    # Current lifecycle epoch (set at claim time)
    lifecycle_epoch_id = Column(
        Integer, ForeignKey("lifecycle_epochs.id"), nullable=True
    )

    # Device specifications
    ip_address = Column(String(45), nullable=True)  # IPv4/IPv6
    mac_address = Column(String(17), nullable=True)
    os_details = Column(String(255), nullable=True)
    local_ip = Column(String(45), nullable=True)
    hostname = Column(String(255), nullable=True)
    wan_ip = Column(String(45), nullable=True)
    firmware_version = Column(String(50), nullable=True)
    last_seen = Column(DateTime(timezone=True), nullable=True)
    last_heartbeat_at = Column(DateTime(timezone=True), nullable=True)
    agent_uptime_seconds = Column(Integer, nullable=True)
    agent_restart_count = Column(Integer, nullable=True, default=0)
    peripherals = Column(JSON, nullable=True)  # Attached device hardware

    # Permissions
    device_permissions = Column(JSON, nullable=True)  # Device permission grants

    # OS capabilities — which permissions this device's OS can support
    capabilities = Column(
        JSON, nullable=True
    )  # Derived from os_details at provision time

    # Push transport registration (meaning 2 of "device_token" in the legacy
    # alias sense) — the push-registration identifier reported during DNA
    # registration (e.g. FCM/APNs/WNS token), plus the derived channel.
    push_token = Column(String(512), nullable=True)  # Push-registration token
    push_channel = Column(String(20), nullable=True)  # fcm | wns | apns | None

    # Configuration
    config = Column(JSON, nullable=True)  # Device-specific configuration

    # Authentication
    api_key_hash = Column(
        String(255), nullable=True
    )  # Hashed API key for device authentication

    # Metadata
    # DEPRECATED: use lifecycle_state — active/pending/suspended → True, unpaired/retired → False
    is_active = Column(Boolean, default=True)
    is_monitored = Column(Boolean, default=False)
    # Operator override: when an operator removes an auto-monitored device, this
    # timestamp suppresses auto re-pinning until it expires.
    monitor_dismissed_until = Column(DateTime(timezone=True), nullable=True)
    is_simulated = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    site = relationship("Site", back_populates="devices")
    jobs = relationship("Job", back_populates="target_device")
    health_checks = relationship("HealthCheck", back_populates="device")
    commands = relationship("DeviceCommand", back_populates="device")
    audit_logs = relationship("AuditLog", back_populates="device")

    # Smart Relationship for Polymorphic Configuration History
    # Joins on string device_id and filters by entity_type='device'
    config_history = relationship(
        "ConfigurationHistory",
        primaryjoin="and_("
        "foreign(ConfigurationHistory.entity_id) == Device.device_id, "
        "ConfigurationHistory.entity_type == 'device'"
        ")",
        viewonly=True,
        uselist=True,
    )

    # Smart Relationship for Error Logs (String ID Match)
    # Commented out because ErrorLog.device_id does not exist in DB yet
    # error_logs = relationship(
    #     "ErrorLog",
    #     primaryjoin="foreign(ErrorLog.device_id) == Device.device_id",
    #     viewonly=True,
    #     uselist=True,
    # )

    # Smart Relationship for Job Outcomes (String ID Match)
    job_outcomes = relationship(
        "JobOutcome",
        primaryjoin="foreign(JobOutcome.device_id) == Device.device_id",
        viewonly=True,
        uselist=True,
    )

    # Smart Relationship for API Request Logs (String ID Match)
    # Commented out because APIRequestLog.device_id does not exist in DB yet
    # api_request_logs = relationship(
    #     "APIRequestLog",
    #     primaryjoin="foreign(APIRequestLog.device_id) == Device.device_id",
    #     viewonly=True,
    #     uselist=True,
    # )

    # Smart Relationship for Push Notification Logs (String ID Match)
    # Commented out because PushNotificationLog.device_id does not exist in DB yet
    # push_logs = relationship(
    #     "PushNotificationLog",
    #     primaryjoin="foreign(PushNotificationLog.device_id) == Device.device_id",
    #     viewonly=True,
    #     uselist=True,
    # )

    # Smart Relationship for User Activities (String ID Match)
    # Commented out because UserActivity.device_id does not exist in DB yet
    # user_activities = relationship(
    #     "UserActivity",
    #     primaryjoin="foreign(UserActivity.device_id) == Device.device_id",
    #     viewonly=True,
    #     uselist=True,
    # )

    # Smart Relationship for Alerts (String ID Match)
    alerts = relationship(
        "Alert",
        primaryjoin="foreign(Alert.device_id) == Device.device_id",
        viewonly=True,
        uselist=True,
        lazy="select",
    )

    # Analytics Relationships
    metrics = relationship(
        "DeviceMetrics",
        back_populates="device",
        lazy="select",
        cascade="all, delete-orphan",
    )

    state_history = relationship(
        "DeviceStateHistory",
        back_populates="device",
        lazy="select",
        cascade="all, delete-orphan",
    )

    lifecycle_epochs = relationship(
        "LifecycleEpoch",
        foreign_keys="LifecycleEpoch.device_id",
        back_populates="device",
        lazy="select",
        cascade="all, delete-orphan",
    )

    credentials = relationship(
        "DeviceCredential",
        back_populates="device",
        lazy="select",
        cascade="all, delete-orphan",
    )

    assignments = relationship(
        "DeviceAssignment",
        back_populates="device",
        lazy="select",
        cascade="all, delete-orphan",
    )

    lifecycle_events = relationship(
        "DeviceLifecycleEvent",
        foreign_keys="DeviceLifecycleEvent.device_id",
        back_populates="device",
        lazy="select",
        cascade="all, delete-orphan",
    )


class DeviceCommand(Base):
    """Command queue for specific devices."""

    __tablename__ = "device_commands"

    id = Column(Integer, primary_key=True, index=True)
    command_id = Column(String(50), unique=True, index=True, nullable=False)  # UUID
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False)

    command_type = Column(
        String(50), nullable=False
    )  # e.g. "restart", "update_config", "ping"
    payload = Column(JSON, nullable=True)

    status = Column(String(20), default=CommandStatus.PENDING)
    result = Column(JSON, nullable=True)

    # Who queued this command. Nullable: rows written before this column
    # existed have no actor, and an empty queue is not an error.
    issued_by = Column(String(255), nullable=True, index=True)

    # Idempotency key for duplicate prevention (Phase C, Item 12).
    # If a command with the same (device_id, idempotency_key) already exists,
    # the new insert is skipped and the existing command is returned.
    idempotency_key = Column(String(36), nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), default=utc_now)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    executed_at = Column(DateTime(timezone=True), nullable=True)

    # Evidence provenance (snapshotted at write time)
    provenance = Column(String(20), nullable=True, index=True)

    # Relationships
    device = relationship("Device", back_populates="commands")


class Job(Base):
    """Job model for tracking device management tasks."""

    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(String(100), unique=True, index=True, nullable=False)

    # Job details
    action = Column(String(100), nullable=False)  # e.g., "Update POS payment config"
    description = Column(Text, nullable=True)
    priority = Column(String(20), default=JobPriority.NORMAL)
    status = Column(String(20), default=JobStatus.PENDING)

    # Targeting
    site_id = Column(Integer, ForeignKey("sites.id"), nullable=False)
    device_id = Column(
        Integer, ForeignKey("devices.id"), nullable=True
    )  # Null for site-wide jobs
    segment = Column(String(100), nullable=True)  # e.g., "pos-terminals"

    # Payload and configuration
    payload = Column(JSON, nullable=True)  # Job-specific data
    config_url = Column(String(500), nullable=True)
    config_version = Column(String(50), nullable=True)
    ttl_seconds = Column(Integer, default=300)  # Time to live
    collapse_key = Column(String(100), nullable=True)  # For push notification grouping

    # Timing
    scheduled_at = Column(DateTime(timezone=True), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Result
    result = Column(JSON, nullable=True)  # Job execution result
    error_message = Column(Text, nullable=True)

    # Audit
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    site = relationship("Site", back_populates="jobs")
    target_device = relationship("Device", back_populates="jobs")
    created_by_user = relationship("User", back_populates="jobs")
    logs = relationship("AuditLog", back_populates="job")


class HealthCheck(Base):
    """Health check model for device monitoring.

    Note: Uses composite primary key (id, timestamp) for TimescaleDB
    hypertable support. SQLite compatibility: autoincrement removed as
    it's not supported for composite primary keys.
    """

    __tablename__ = "health_checks"

    id = Column(Integer, Sequence("health_checks_id_seq"), primary_key=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False)

    # Health status
    is_healthy = Column(Boolean, nullable=False)
    response_time_ms = Column(Integer, nullable=True)
    status_code = Column(Integer, nullable=True)
    endpoint = Column(String(200), nullable=True)  # Health check endpoint

    # Results
    response_data = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)

    # Timing - primary key component for TimescaleDB partitioning
    timestamp = Column(
        DateTime(timezone=True),
        primary_key=True,
        default=utc_now,
        nullable=False,
    )

    # Relationships
    device = relationship("Device", back_populates="health_checks")


class AuditLog(Base):
    """Audit log model for tracking system events."""

    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)

    # Event details
    event_type = Column(
        String(50), nullable=False
    )  # e.g., "job_created", "device_updated"
    description = Column(Text, nullable=False)

    # Context
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=True)
    site_id = Column(Integer, ForeignKey("sites.id"), nullable=True)

    # Data
    old_values = Column(JSON, nullable=True)
    new_values = Column(JSON, nullable=True)
    event_metadata = Column(
        JSON, nullable=True
    )  # Renamed from 'metadata' to avoid SQLAlchemy conflict

    # Request context
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(String(500), nullable=True)

    # Timing
    created_at = Column(DateTime(timezone=True), default=utc_now)

    # Relationships
    job = relationship("Job", back_populates="logs")
    device = relationship("Device", back_populates="audit_logs")


class DeviceAssignment(Base):
    """Assignment history: records which site a device belonged to.

    Each row represents one assignment period.  Only one row per device
    may have ``is_current = True`` at any time.  Historical rows are
    retained so that old telemetry retains its ownership scope.
    """

    __tablename__ = "device_assignments"

    id = Column(Integer, primary_key=True, index=True)
    assignment_id = Column(String(36), unique=True, index=True, nullable=False)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False, index=True)
    site_id = Column(Integer, ForeignKey("sites.id"), nullable=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True)

    assignment_reason = Column(
        String(100), nullable=True
    )  # e.g. "initial_enrolment", "transfer", "reassignment"
    assigned_at = Column(DateTime(timezone=True), nullable=False)
    unassigned_at = Column(DateTime(timezone=True), nullable=True)

    is_current = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    # Relationships
    device = relationship("Device", back_populates="assignments")
    site = relationship("Site")
    tenant = relationship("Tenant")


class DeviceLifecycleEvent(Base):
    """A single lifecycle-state transition for a device.

    Every transition (pending → active, active → suspended,
    active → unpaired, etc.) produces one event.  This provides
    an auditable, ordered history independent of the AuditLog
    (which is broader in scope).
    """

    __tablename__ = "device_lifecycle_events"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String(36), unique=True, index=True, nullable=False)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False, index=True)
    epoch_id = Column(
        Integer, ForeignKey("lifecycle_epochs.id"), nullable=True, index=True
    )

    from_state = Column(String(20), nullable=True)  # previous lifecycle_state
    to_state = Column(String(20), nullable=True)  # new lifecycle_state

    triggered_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    triggered_by_device_id = Column(Integer, ForeignKey("devices.id"), nullable=True)

    reason = Column(Text, nullable=True)
    idempotency_key = Column(String(100), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    # Relationships
    device = relationship(
        "Device",
        foreign_keys=[device_id],
        back_populates="lifecycle_events",
    )
    triggered_by_device = relationship(
        "Device",
        foreign_keys=[triggered_by_device_id],
    )
    triggered_by_user = relationship("User")
    epoch = relationship("LifecycleEpoch")


class InvestigationSession(Base):
    """A technician's investigation (conversation) session.

    Backend-owned: the server is the authoritative store for messages, runs,
    and outcomes. Browser storage may keep a draft or a selected session id,
    but the conversation record lives here so it survives refreshes, device
    changes, and backend restarts.
    """

    __tablename__ = "investigation_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String(36), unique=True, index=True, nullable=False)
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # Explicit site/device scope. NULL means "no specific scope" (admin/global).
    site_id = Column(Integer, ForeignKey("sites.id"), nullable=True, index=True)
    device_id = Column(String(50), nullable=True, index=True)

    title = Column(String(200), nullable=True)
    status = Column(String(20), nullable=False, default="active", index=True)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    last_message_at = Column(DateTime(timezone=True), nullable=True)

    owner = relationship("User")
    site = relationship("Site")
    messages = relationship(
        "InvestigationMessage",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="InvestigationMessage.sequence",
    )
    runs = relationship(
        "InvestigationRun",
        back_populates="session",
        cascade="all, delete-orphan",
    )


class InvestigationMessage(Base):
    """A single message in an investigation session."""

    __tablename__ = "investigation_messages"

    id = Column(Integer, primary_key=True, index=True)
    message_id = Column(String(36), unique=True, index=True, nullable=False)
    session_id = Column(
        Integer, ForeignKey("investigation_sessions.id"), nullable=False, index=True
    )

    role = Column(String(20), nullable=False)  # "user" | "assistant"
    content = Column(Text, nullable=False)
    sequence = Column(Integer, nullable=False, index=True)

    # Evidence / validation metadata (assistant turns only).
    trust = Column(JSON, nullable=True)
    routing = Column(JSON, nullable=True)
    sources = Column(JSON, nullable=True)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    session = relationship("InvestigationSession", back_populates="messages")


class InvestigationRun(Base):
    """One unit of work triggered by a single submitted message.

    A run tracks the lifecycle of answering one user message: pending ->
    running -> completed / cancelled / failed. Run outcomes are persisted so
    an investigation can be resumed and its history inspected.
    """

    __tablename__ = "investigation_runs"

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(String(36), unique=True, index=True, nullable=False)
    session_id = Column(
        Integer, ForeignKey("investigation_sessions.id"), nullable=False, index=True
    )
    # The user message that triggered this run (nullable for legacy rows).
    message_id = Column(
        Integer, ForeignKey("investigation_messages.id"), nullable=True, index=True
    )

    status = Column(String(20), nullable=False, default="pending", index=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    error = Column(Text, nullable=True)

    session = relationship("InvestigationSession", back_populates="runs")
    message = relationship("InvestigationMessage")


# Database engine and session configuration
def create_database_engine(database_url: str = "sqlite:///./homepot.db") -> Engine:
    """Create database engine with appropriate configuration."""
    if database_url.startswith("sqlite"):
        # SQLite specific configuration
        engine = create_engine(
            database_url,
            connect_args={"check_same_thread": False},  # Allow multiple threads
            echo=False,  # Set to True for SQL debugging
        )
    else:
        # PostgreSQL and other databases
        engine = create_engine(database_url, echo=False)

    return engine


def create_tables(engine: Engine) -> None:
    """Create all tables in the database."""
    Base.metadata.create_all(bind=engine)


def get_session_maker(engine: Engine) -> sessionmaker:
    """Create session maker for database operations."""
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)
