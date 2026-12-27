"""Service layer for agent registration, heartbeat, telemetry, and provisioning."""

from datetime import datetime, timedelta, timezone
import re
import secrets
from typing import Any, Dict, List, Sequence, cast
import uuid

from sqlalchemy.orm import Session

from homepot.app.auth_utils import hash_password
from homepot.app.repositories.agent_repository import AgentRepository
from homepot.app.schemas.agent import (
    AgentHeartbeatRequest,
    AgentRegisterRequest,
    AgentTelemetryRequest,
)
from homepot.app.schemas.bootstrap import BootstrapProvisionRequest
from homepot.app.schemas.permissions import derive_capabilities, derive_push_channel
from homepot.app.schemas.provision import DeviceProvisionRequest
from homepot.app.services.lifecycle_service import LifecycleService
from homepot.canonical_ids import generate_device_id
from homepot.config import get_settings
from homepot.models import (
    ConnectivityState,
    DeviceCredential,
    DeviceStatus,
    EnrollmentMethod,
    HealthState,
    LifecycleEpoch,
    LifecycleState,
    derive_provenance,
)


def _utc_now() -> datetime:
    """Return current UTC timestamp."""
    return datetime.now(timezone.utc)


def _generate_unique_device_id(repository: AgentRepository) -> str:
    """Generate a canonical, collision-free device ID."""
    device_id = generate_device_id()
    while repository.get_device_by_device_id(device_id):
        device_id = generate_device_id()
    return device_id


_INTEGRITY_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_AGENT_INTEGRITY_BASELINES_KEY = "agent_integrity_baselines"
_VALID_INTEGRITY_SCOPES = {"source", "frozen"}


def _resolve_agent_file_integrity(
    repository: AgentRepository,
    device: Any,
    *,
    digest: str | None,
    scope: str | None,
    reported: str | None,
) -> str | None:
    """Derive match/mismatch/unknown from the agent's self-reported digest.

    The first digest seen for a device, scope, and agent version becomes the
    trusted baseline (trust on first use). Later reports are compared against
    it; a version change reseeds the baseline and reports ``unknown`` for that
    cycle. Without a digest the agent's own verdict is passed through so older
    agents keep working.
    """
    if not digest or not scope:
        return reported
    normalized = digest.strip().lower()
    if scope not in _VALID_INTEGRITY_SCOPES or not _INTEGRITY_DIGEST_RE.match(
        normalized
    ):
        return "unknown"

    config = dict(cast(Dict[str, Any], device.config or {}))
    baselines = dict(
        cast(Dict[str, Any], config.get(_AGENT_INTEGRITY_BASELINES_KEY) or {})
    )
    agent_version = config.get("agent_version")
    baseline = baselines.get(scope)
    if not isinstance(baseline, dict) or baseline.get("version") != agent_version:
        baselines[scope] = {"version": agent_version, "digest": normalized}
        config[_AGENT_INTEGRITY_BASELINES_KEY] = baselines
        device.config = config
        repository.save_device(device)
        return "unknown"
    if baseline.get("digest") == normalized:
        return "match"
    return "mismatch"


class DuplicateDeviceNameError(ValueError):
    """Raised when a device name is already assigned within its site."""


class AgentService:
    """Service class that contains business logic for agent APIs."""

    def __init__(self, db: Session) -> None:
        """Initialize service with a database-backed repository."""
        self.db = db
        self.repository = AgentRepository(db)
        self.lifecycle = LifecycleService(db)

    def update_device(self, payload: AgentRegisterRequest) -> dict:
        """Update existing device DNA or create a new device."""
        try:
            device = self.repository.get_device_by_device_id(payload.device_id)

            if device:
                if device.lifecycle_state == LifecycleState.PENDING.value:
                    self.lifecycle.transition(
                        device,
                        LifecycleState.ACTIVE,
                        changed_by=f"device:{payload.device_id}",
                        reason="Device registration completed",
                    )

                updated = self.repository.update_device_registration(
                    device=device,
                    mac_address=payload.mac_address,
                    os_details=payload.os_details,
                    local_ip=payload.local_ip,
                    wan_ip=payload.wan_ip,
                    ip_address=payload.local_ip,
                    firmware_version=payload.firmware_version,
                    peripherals=payload.peripherals,
                )

                if payload.os_details:
                    updated_obj = cast(Any, updated)
                    os_config = dict(cast(Dict[str, Any], updated_obj.config or {}))
                    if os_config.get("os") != payload.os_details:
                        os_config["os"] = payload.os_details
                        updated_obj.config = os_config
                        self.repository.save_device(updated)

                if payload.device_token is not None:
                    updated_obj = cast(Any, updated)
                    updated_obj.push_token = payload.device_token
                    updated_obj.push_channel = derive_push_channel(payload.os_details)
                    self.repository.save_device(updated)

                if payload.device_source:
                    updated_obj = cast(Any, updated)
                    existing_config: Dict[str, Any] = dict(
                        cast(Dict[str, Any], updated_obj.config or {})
                    )
                    existing_config["device_source"] = payload.device_source
                    updated_obj.config = existing_config
                    self.repository.save_device(updated)

                if payload.agent_version:
                    updated_obj = cast(Any, updated)
                    existing_config = dict(
                        cast(Dict[str, Any], updated_obj.config or {})
                    )
                    existing_config["agent_version"] = payload.agent_version
                    updated_obj.config = existing_config
                    self.repository.save_device(updated)

                if payload.hostname:
                    updated_obj = cast(Any, updated)
                    hostname = payload.hostname[:255]
                    updated_obj.hostname = hostname
                    existing_config = dict(
                        cast(Dict[str, Any], updated_obj.config or {})
                    )
                    existing_config["hostname"] = hostname
                    updated_obj.config = existing_config
                    self.repository.save_device(updated)

                if payload.hardware:
                    updated_obj = cast(Any, updated)
                    existing_config = dict(
                        cast(Dict[str, Any], updated_obj.config or {})
                    )
                    existing_config["hardware"] = payload.hardware
                    updated_obj.config = existing_config
                    self.repository.save_device(updated)

                return {
                    "device_id": updated.device_id,
                    "site_id": updated.site.site_id if updated.site else None,
                    "lifecycle_state": updated.lifecycle_state,
                    "mac_address": updated.mac_address,
                    "os_details": updated.os_details,
                    "local_ip": updated.local_ip,
                    "wan_ip": updated.wan_ip,
                    "peripherals": updated.peripherals,
                    "created": False,
                }

            if not payload.site_id:
                raise ValueError("site_id is required to create a new device")

            site = self.repository.get_site_by_site_id(payload.site_id)
            if not site or not site.id:
                raise LookupError(f"Site '{payload.site_id}' not found")

            is_emulator_dna = payload.device_source == "emulator"
            created = self.repository.create_device(
                device_id=payload.device_id,
                name=payload.device_name or payload.device_id,
                device_type=payload.device_type,
                site_pk=int(site.id),
                mac_address=payload.mac_address,
                os_details=payload.os_details,
                local_ip=payload.local_ip,
                wan_ip=payload.wan_ip,
                ip_address=payload.local_ip,
                firmware_version=payload.firmware_version,
                lifecycle_state=LifecycleState.ACTIVE.value,
                enrollment_method=(
                    EnrollmentMethod.EMULATED.value if is_emulator_dna else None
                ),
                is_simulated=is_emulator_dna,
            )

            created_obj = cast(Any, created)
            created_obj.capabilities = derive_capabilities(payload.os_details)

            # A successful registration proves connectivity: stamp the heartbeat
            # so the device reports online immediately instead of waiting for
            # the first heartbeat cycle.
            now = datetime.now(timezone.utc)
            created_obj.last_seen = now
            created_obj.last_heartbeat_at = now
            created_obj.status = ConnectivityState.ONLINE.value
            created_obj.health_state = HealthState.HEALTHY.value

            if is_emulator_dna:
                existing_config = dict(cast(Dict[str, Any], created_obj.config or {}))
                existing_config["device_source"] = "emulator"
                created_obj.config = existing_config

            if payload.agent_version:
                existing_config = dict(cast(Dict[str, Any], created_obj.config or {}))
                existing_config["agent_version"] = payload.agent_version
                created_obj.config = existing_config

            if payload.os_details:
                created_config = dict(cast(Dict[str, Any], created_obj.config or {}))
                created_config["os"] = payload.os_details
                created_obj.config = created_config

            if payload.device_token is not None:
                created_obj.push_token = payload.device_token
                created_obj.push_channel = derive_push_channel(payload.os_details)

            self.repository.save_device(created)

            return {
                "device_id": created.device_id,
                "site_id": site.site_id,
                "lifecycle_state": created.lifecycle_state,
                "mac_address": created.mac_address,
                "os_details": created.os_details,
                "local_ip": created.local_ip,
                "wan_ip": created.wan_ip,
                "created": True,
            }

        except Exception as e:
            raise e

    def update_heartbeat(self, payload: AgentHeartbeatRequest) -> dict:
        """Update a device heartbeat timestamp and return heartbeat metadata.

        ``last_heartbeat_at`` is set to server receive time, not the device's
        ``payload.timestamp``, so connectivity cannot be corrupted by a drifting
        device clock. The device-reported timestamp is kept only for display in
        the response (and is independently preserved in telemetry).
        """
        try:
            device = self.repository.get_device_by_device_id(payload.device_id)
            if not device:
                raise LookupError(f"Device '{payload.device_id}' not found")

            self.lifecycle.assert_active(device)

            # Server-authoritative receive time for connectivity; matches the
            # emulator path (agents.py), which already uses server `now`.
            received_at = _utc_now()

            # Detect if device was previously offline (for reason classification)
            was_offline = False
            prev_heartbeat = device.last_heartbeat_at
            prev_uptime = device.agent_uptime_seconds
            prev_restart_count = device.agent_restart_count
            if prev_heartbeat is not None:
                hb = prev_heartbeat
                if hb.tzinfo is None:
                    hb = hb.replace(tzinfo=timezone.utc)
                offline_seconds = (received_at - hb).total_seconds()
                if offline_seconds > 120:  # 2 minutes = likely offline
                    was_offline = True

            updated = self.repository.update_last_heartbeat(
                device, received_at, online=payload.online
            )
            # Store agent health fields if provided
            if payload.agent_uptime_seconds is not None:
                cast(Any, updated).agent_uptime_seconds = payload.agent_uptime_seconds
            if payload.agent_restart_count is not None:
                cast(Any, updated).agent_restart_count = payload.agent_restart_count

            # Classify offline reason when device comes back after being offline
            offline_reason = None
            if was_offline and payload.online:
                new_uptime = payload.agent_uptime_seconds
                new_restart = payload.agent_restart_count
                uptime_reset = (
                    new_uptime is not None
                    and prev_uptime is not None
                    and new_uptime < prev_uptime
                )
                restart_increased = (
                    new_restart is not None
                    and prev_restart_count is not None
                    and new_restart > prev_restart_count
                )
                offline_duration = (
                    (
                        received_at - prev_heartbeat.replace(tzinfo=timezone.utc)
                    ).total_seconds()
                    if prev_heartbeat is not None
                    else 0
                )
                if uptime_reset or restart_increased:
                    if (
                        offline_duration
                        < get_settings().devices.crash_restart_window_seconds
                    ):
                        offline_reason = "agent_crash"
                    else:
                        offline_reason = "power_loss"
                else:
                    offline_reason = "network_partition"

            if payload.task_health is not None:
                if cast(Any, updated).config is None:
                    cast(Any, updated).config = {}
                cast(Any, updated).config = {
                    **(cast(Any, updated).config or {}),
                    "task_health": payload.task_health,
                }
            if offline_reason is not None:
                if cast(Any, updated).config is None:
                    cast(Any, updated).config = {}
                cast(Any, updated).config = {
                    **(cast(Any, updated).config or {}),
                    "last_offline_reason": offline_reason,
                    "last_offline_at": (
                        prev_heartbeat.isoformat() if prev_heartbeat else None
                    ),
                }
            self.repository.db.add(updated)
            self.repository.db.commit()
            self.repository.db.refresh(updated)
            return {
                "device_id": updated.device_id,
                "last_heartbeat_at": (
                    updated.last_heartbeat_at.isoformat()
                    if updated.last_heartbeat_at
                    else payload.timestamp.isoformat()
                ),
                "agent_uptime_seconds": updated.agent_uptime_seconds,
                "agent_restart_count": updated.agent_restart_count,
                "offline_reason": offline_reason,
            }
        except LookupError:
            raise
        except ValueError as e:
            raise ValueError(str(e))
        except Exception as e:
            raise e

    def save_telemetry(
        self,
        payload: AgentTelemetryRequest | Sequence[AgentTelemetryRequest],
    ) -> dict:
        """Store one or many telemetry records for a device."""
        try:
            if isinstance(payload, AgentTelemetryRequest):
                device = self.repository.get_device_by_device_id(payload.device_id)
                if not device or not device.id:
                    raise LookupError(f"Device '{payload.device_id}' not found")

                provenance = derive_provenance(device)
                agent_file_integrity = _resolve_agent_file_integrity(
                    self.repository,
                    device,
                    digest=payload.agent_file_integrity_digest,
                    scope=payload.agent_file_integrity_scope,
                    reported=payload.agent_file_integrity,
                )
                # Telemetry proves the device is still reachable, so refresh
                # last_seen even when no heartbeat is received. Connectivity
                # itself remains heartbeat-driven.
                cast(Any, device).last_seen = _utc_now()
                self.repository.save_device(device)

                self.repository.save_telemetry_entry(
                    device_pk=int(device.id),
                    timestamp=payload.timestamp,
                    cpu_usage=payload.cpu_usage,
                    memory_usage=payload.memory_usage,
                    disk_usage=payload.disk_usage,
                    disk_io_bytes_s=payload.disk_io_bytes_s,
                    uptime_seconds=payload.uptime_seconds,
                    network_latency_ms=payload.network_latency_ms,
                    network_download_bytes_s=payload.network_download_bytes_s,
                    network_upload_bytes_s=payload.network_upload_bytes_s,
                    active_connections=payload.active_connections,
                    wifi_signal_dbm=payload.wifi_signal_dbm,
                    wifi_link_rate_mbps=payload.wifi_link_rate_mbps,
                    battery_percent=payload.battery_percent,
                    battery_charging=payload.battery_charging,
                    battery_soh_percent=payload.battery_soh_percent,
                    battery_cycle_count=payload.battery_cycle_count,
                    cpu_temp_c=payload.cpu_temp_c,
                    system_temp_c=payload.system_temp_c,
                    gpu_temp_c=payload.gpu_temp_c,
                    cpu_speed_mhz=payload.cpu_speed_mhz,
                    cpu_speed_max_mhz=payload.cpu_speed_max_mhz,
                    av_status=payload.av_status,
                    av_real_time_protection=payload.av_real_time_protection,
                    av_definitions_age_days=payload.av_definitions_age_days,
                    active_threat_count=payload.active_threat_count,
                    firewall_status=payload.firewall_status,
                    agent_file_integrity=agent_file_integrity,
                    agent_file_integrity_digest=payload.agent_file_integrity_digest,
                    agent_file_integrity_scope=payload.agent_file_integrity_scope,
                    agent_file_integrity_file_count=(
                        payload.agent_file_integrity_file_count
                    ),
                    os_security_update_age_days=payload.os_security_update_age_days,
                    disk_encryption_status=payload.disk_encryption_status,
                    secure_boot_status=payload.secure_boot_status,
                    pending_reboot=payload.pending_reboot,
                    pending_update_count=payload.pending_update_count,
                    app_service_status=payload.app_service_status,
                    app_service_name=payload.app_service_name,
                    clock_skew_seconds=payload.clock_skew_seconds,
                    wifi_band=payload.wifi_band,
                    wifi_channel=payload.wifi_channel,
                    network_interface_errors=payload.network_interface_errors,
                    packet_loss_percent=payload.packet_loss_percent,
                    network_quality_status=payload.network_quality_status,
                    smart_disk_status=payload.smart_disk_status,
                    thermal_throttling=payload.thermal_throttling,
                    provenance=provenance.value if provenance else None,
                    collection_interval_seconds=payload.collection_interval_seconds,
                )

                return {
                    "device_id": payload.device_id,
                    "saved_count": 1,
                }

            entries = list(payload)
            if not entries:
                raise ValueError("Telemetry payload list cannot be empty")

            first_device_id = entries[0].device_id
            if any(item.device_id != first_device_id for item in entries):
                raise ValueError("All telemetry entries must have the same device_id")

            device = self.repository.get_device_by_device_id(first_device_id)
            if not device or not device.id:
                raise LookupError(f"Device '{first_device_id}' not found")

            # Telemetry proves the device is still reachable, so refresh
            # last_seen even when no heartbeat is received.
            cast(Any, device).last_seen = _utc_now()
            self.repository.save_device(device)

            serialized_entries = []
            for item in entries:
                agent_file_integrity = _resolve_agent_file_integrity(
                    self.repository,
                    device,
                    digest=item.agent_file_integrity_digest,
                    scope=item.agent_file_integrity_scope,
                    reported=item.agent_file_integrity,
                )
                serialized_entries.append(
                    {
                        "cpu_usage": item.cpu_usage,
                        "memory_usage": item.memory_usage,
                        "disk_usage": item.disk_usage,
                        "disk_io_bytes_s": item.disk_io_bytes_s,
                        "uptime_seconds": item.uptime_seconds,
                        "network_latency_ms": item.network_latency_ms,
                        "network_download_bytes_s": item.network_download_bytes_s,
                        "network_upload_bytes_s": item.network_upload_bytes_s,
                        "active_connections": item.active_connections,
                        "wifi_signal_dbm": item.wifi_signal_dbm,
                        "wifi_link_rate_mbps": item.wifi_link_rate_mbps,
                        "battery_percent": item.battery_percent,
                        "battery_charging": item.battery_charging,
                        "battery_soh_percent": item.battery_soh_percent,
                        "battery_cycle_count": item.battery_cycle_count,
                        "cpu_temp_c": item.cpu_temp_c,
                        "system_temp_c": item.system_temp_c,
                        "gpu_temp_c": item.gpu_temp_c,
                        "cpu_speed_mhz": item.cpu_speed_mhz,
                        "cpu_speed_max_mhz": item.cpu_speed_max_mhz,
                        "av_status": item.av_status,
                        "av_real_time_protection": item.av_real_time_protection,
                        "av_definitions_age_days": item.av_definitions_age_days,
                        "active_threat_count": item.active_threat_count,
                        "firewall_status": item.firewall_status,
                        "agent_file_integrity": agent_file_integrity,
                        "agent_file_integrity_digest": (
                            item.agent_file_integrity_digest
                        ),
                        "agent_file_integrity_scope": item.agent_file_integrity_scope,
                        "agent_file_integrity_file_count": (
                            item.agent_file_integrity_file_count
                        ),
                        "os_security_update_age_days": (
                            item.os_security_update_age_days
                        ),
                        "disk_encryption_status": item.disk_encryption_status,
                        "secure_boot_status": item.secure_boot_status,
                        "pending_reboot": item.pending_reboot,
                        "pending_update_count": item.pending_update_count,
                        "app_service_status": item.app_service_status,
                        "app_service_name": item.app_service_name,
                        "clock_skew_seconds": item.clock_skew_seconds,
                        "wifi_band": item.wifi_band,
                        "wifi_channel": item.wifi_channel,
                        "network_interface_errors": item.network_interface_errors,
                        "packet_loss_percent": item.packet_loss_percent,
                        "network_quality_status": item.network_quality_status,
                        "smart_disk_status": item.smart_disk_status,
                        "thermal_throttling": item.thermal_throttling,
                        "timestamp": item.timestamp,
                    }
                )

            provenance = derive_provenance(device)
            self.repository.save_telemetry_bulk(
                device_pk=int(device.id),
                entries=serialized_entries,
                provenance=provenance.value if provenance else None,
                collection_interval_seconds=entries[0].collection_interval_seconds,
            )

            return {
                "device_id": first_device_id,
                "saved_count": len(entries),
            }

        except LookupError:
            raise
        except ValueError as e:
            raise ValueError(f"Invalid telemetry data: {str(e)}")
        except Exception as e:
            raise Exception(f"Failed to save telemetry: {str(e)}")

    def provision_device(
        self, payload: DeviceProvisionRequest, provisioned_by: str
    ) -> dict:
        """Provision a new device and return one-time credentials.

        Uses the authenticated user's identity (``provisioned_by``) instead
        of the caller-provided ``payload.user_identity``.  Atomically creates
        the device, a lifecycle epoch, and device credentials.
        """
        try:
            site = self.repository.get_site_by_site_id(payload.site_id)
            if not site or not site.id:
                raise LookupError(f"Site '{payload.site_id}' not found")

            device_id = _generate_unique_device_id(self.repository)
            api_key = secrets.token_urlsafe(32)
            device_token = secrets.token_urlsafe(24)

            created = self.repository.create_device(
                device_id=device_id,
                name=payload.device_name or device_id,
                device_type=payload.device_type,
                device_role=payload.device_role,
                site_pk=int(site.id),
                mac_address=None,
                os_details=payload.os_details,
                local_ip=None,
                wan_ip=None,
                lifecycle_state=LifecycleState.PENDING.value,
                enrollment_method=EnrollmentMethod.SELF_ENROLLED.value,
            )

            created_obj = cast(Any, created)
            created_obj.api_key_hash = hash_password(api_key)
            created_obj.capabilities = derive_capabilities(payload.os_details)

            existing_config: Dict[str, Any] = dict(
                cast(Dict[str, Any], created_obj.config or {})
            )
            existing_config.update(
                {
                    "provisioned_by": provisioned_by,
                    "provisioning_method": (
                        "sso" if payload.sso_token else "manual_identity"
                    ),
                    "os": payload.os_details,
                    "device_token": device_token,
                }
            )
            created_obj.config = existing_config
            created_obj.last_heartbeat_at = None

            self.repository.save_device(created)

            # Create lifecycle epoch for the self-enrolment
            epoch_id = str(uuid.uuid4())
            epoch = LifecycleEpoch(
                epoch_id=epoch_id,
                device_id=created.id,
                site_id=site.id,
                tenant_id=site.tenant_id,
                claimed_at=_utc_now(),
                enrolment_method=EnrollmentMethod.SELF_ENROLLED.value,
            )
            self.db.add(epoch)
            self.db.flush()

            created.lifecycle_epoch_id = epoch.id  # type: ignore[assignment]

            # Create tracked credential record
            credential_id = str(uuid.uuid4())
            credential = DeviceCredential(
                credential_id=credential_id,
                device_id=created.id,
                key_hash=hash_password(api_key),
                is_active=True,
                expires_at=datetime.now(timezone.utc) + timedelta(days=365),
            )
            self.db.add(credential)

            # Transition from PENDING to ACTIVE with audit trail
            self.lifecycle.transition(
                created,
                LifecycleState.ACTIVE,
                changed_by=f"user:{provisioned_by}",
                reason="Self-enrolment via provision endpoint",
            )

            return {
                "device_id": created.device_id,
                "api_key": api_key,
                "secret_key": api_key,
                "device_token": device_token,
                "site_id": site.site_id,
                "created_at": created.created_at,
                "epoch_id": epoch_id,
            }

        except LookupError:
            raise
        except ValueError as e:
            raise ValueError(f"Invalid provision request: {str(e)}")
        except Exception:
            raise Exception("Failed to provision device")

    def bootstrap_provision_device(self, payload: BootstrapProvisionRequest) -> dict:
        """Provision a new device authenticated by site bootstrap key.

        Similar to ``provision_device`` but uses a bootstrap key for
        authentication instead of an SSO user identity.  The device
        is created directly in ACTIVE state with credentials.
        """
        try:
            site = self.repository.get_site_by_site_id(payload.site_id)
            if not site or not site.id:
                raise LookupError(f"Site '{payload.site_id}' not found")

            device_id = _generate_unique_device_id(self.repository)
            api_key = secrets.token_urlsafe(32)

            requested_name = (payload.device_name or "").strip() or device_id
            if self.repository.device_name_exists_in_site(int(site.id), requested_name):
                raise DuplicateDeviceNameError(
                    f"Device name '{requested_name}' is already in use in site "
                    f"'{payload.site_id}'. Choose a different device name."
                )

            is_emulator = payload.provisioning_source == "emulator"
            created = self.repository.create_device(
                device_id=device_id,
                name=requested_name,
                device_type=payload.device_type,
                device_role=payload.device_role,
                site_pk=int(site.id),
                mac_address=None,
                os_details=payload.os_details,
                local_ip=None,
                wan_ip=None,
                lifecycle_state=LifecycleState.PENDING.value,
                enrollment_method=(
                    EnrollmentMethod.EMULATED.value
                    if is_emulator
                    else EnrollmentMethod.SELF_ENROLLED.value
                ),
                is_simulated=is_emulator,
            )

            created_obj = cast(Any, created)
            created_obj.api_key_hash = hash_password(api_key)
            created_obj.capabilities = derive_capabilities(payload.os_details)

            existing_config: Dict[str, Any] = dict(
                cast(Dict[str, Any], created_obj.config or {})
            )
            existing_config.update(
                {
                    "provisioning_method": "bootstrap_key",
                    "os": payload.os_details,
                }
            )
            if is_emulator:
                existing_config["device_source"] = "emulator"
            created_obj.config = existing_config
            created_obj.last_heartbeat_at = None

            self.repository.save_device(created)

            epoch_id = str(uuid.uuid4())
            epoch = LifecycleEpoch(
                epoch_id=epoch_id,
                device_id=created.id,
                site_id=site.id,
                tenant_id=site.tenant_id,
                claimed_at=_utc_now(),
                enrolment_method=EnrollmentMethod.SELF_ENROLLED.value,
            )
            self.db.add(epoch)
            self.db.flush()

            created.lifecycle_epoch_id = epoch.id

            credential_id = str(uuid.uuid4())
            credential = DeviceCredential(
                credential_id=credential_id,
                device_id=created.id,
                key_hash=hash_password(api_key),
                is_active=True,
                expires_at=datetime.now(timezone.utc) + timedelta(days=365),
            )
            self.db.add(credential)

            self.lifecycle.transition(
                created,
                LifecycleState.ACTIVE,
                changed_by="device:bootstrap",
                reason="Self-enrolment via bootstrap key",
            )

            return {
                "device_id": created.device_id,
                "api_key": api_key,
                "site_id": site.site_id,
                "created_at": created.created_at,
                "epoch_id": epoch_id,
            }

        except DuplicateDeviceNameError:
            raise
        except LookupError:
            raise
        except ValueError as e:
            raise ValueError(f"Invalid bootstrap provision request: {str(e)}")
        except Exception:
            raise Exception("Failed to bootstrap provision device")

    def device_name_available(self, site_id: str, name: str) -> bool:
        """Return True if the name is not used by a live device in the site."""
        site = self.repository.get_site_by_site_id(site_id)
        if not site or not site.id:
            raise LookupError(f"Site '{site_id}' not found")
        return not self.repository.device_name_exists_in_site(
            int(site.id), name.strip()
        )

    def get_device_status(self, device_id: str) -> dict:
        """Return lifecycle, connectivity, and health state for a device."""
        try:
            device = self.repository.get_device_by_device_id(device_id)
            if not device:
                raise LookupError(f"Device '{device_id}' not found")

            heartbeat = device.last_heartbeat_at
            lifecycle = device.lifecycle_state or LifecycleState.PENDING.value

            # Connectivity must agree with the dashboard rule
            # (`_compute_connectivity` in DevicesEndpoints): a device that is not
            # active, or that gracefully reported offline, is offline regardless
            # of heartbeat recency. Only compare heartbeat age for active
            # devices, using the same configured threshold.
            if heartbeat:
                heartbeat_utc = heartbeat
                if heartbeat_utc.tzinfo is None:
                    heartbeat_utc = heartbeat_utc.replace(tzinfo=timezone.utc)

            if lifecycle != LifecycleState.ACTIVE.value:
                connectivity = ConnectivityState.OFFLINE.value
            elif device.status == DeviceStatus.OFFLINE.value:
                connectivity = ConnectivityState.OFFLINE.value
            elif not heartbeat:
                connectivity = ConnectivityState.UNKNOWN.value
            else:
                current_time = _utc_now()
                is_online = (current_time - heartbeat_utc) <= timedelta(
                    seconds=get_settings().devices.device_offline_threshold
                )
                connectivity = (
                    ConnectivityState.ONLINE.value
                    if is_online
                    else ConnectivityState.OFFLINE.value
                )

            return {
                "device_id": device.device_id,
                "lifecycle_state": lifecycle,
                "connectivity_state": connectivity,
                "health_state": device.health_state or HealthState.UNKNOWN.value,
                "last_heartbeat_at": (heartbeat_utc.isoformat() if heartbeat else None),
            }

        except LookupError:
            raise
        except ValueError as e:
            raise ValueError(f"Invalid device status request: {str(e)}")
        except Exception:
            raise Exception("Failed to fetch device status")

    def get_latest_metrics(self, device_id: str) -> dict:
        """Return the most recent telemetry metrics for a device, or empty values."""
        try:
            device = self.repository.get_device_by_device_id(device_id)
            if not device or not device.id:
                raise LookupError(f"Device '{device_id}' not found")

            metric = self.repository.get_latest_metrics(device_pk=int(device.id))
            if metric is None:
                return {
                    "device_id": device.device_id,
                    "cpu_percent": None,
                    "memory_percent": None,
                    "disk_percent": None,
                    "network_latency_ms": None,
                    "uptime_seconds": None,
                    "timestamp": None,
                }

            extra_raw = metric.extra_metrics
            extra: Dict[str, Any] = (
                cast(Dict[str, Any], extra_raw) if isinstance(extra_raw, dict) else {}
            )
            return {
                "device_id": device.device_id,
                "cpu_percent": metric.cpu_percent,
                "memory_percent": metric.memory_percent,
                "disk_percent": metric.disk_percent,
                "network_latency_ms": metric.network_latency_ms,
                "uptime_seconds": extra.get("uptime_seconds"),
                "disk_io_bytes_s": extra.get("disk_io_bytes_s"),
                "timestamp": metric.timestamp.isoformat(),
            }

        except LookupError:
            raise
        except Exception:
            raise Exception("Failed to fetch device metrics")

    def get_metrics_history(self, device_id: str, limit: int) -> List[Dict[str, Any]]:
        """Return a time-ordered list of telemetry samples for a device.

        Each sample matches the shape of :meth:`get_latest_metrics` so the
        User App can chart CPU/memory/disk/network/uptime over time.
        """
        try:
            device = self.repository.get_device_by_device_id(device_id)
            if not device or not device.id:
                raise LookupError(f"Device '{device_id}' not found")

            metrics = self.repository.get_metrics_history(
                device_pk=int(device.id), limit=max(1, min(limit, 500))
            )
            history: List[Dict[str, Any]] = []
            for metric in metrics:
                extra_raw = metric.extra_metrics
                extra: Dict[str, Any] = (
                    cast(Dict[str, Any], extra_raw)
                    if isinstance(extra_raw, dict)
                    else {}
                )
                history.append(
                    {
                        "device_id": device.device_id,
                        "cpu_percent": metric.cpu_percent,
                        "memory_percent": metric.memory_percent,
                        "disk_percent": metric.disk_percent,
                        "network_latency_ms": metric.network_latency_ms,
                        "uptime_seconds": extra.get("uptime_seconds"),
                        "disk_io_bytes_s": extra.get("disk_io_bytes_s"),
                        "timestamp": metric.timestamp.isoformat(),
                    }
                )
            return history

        except LookupError:
            raise
        except Exception:
            raise Exception("Failed to fetch device metrics history")
