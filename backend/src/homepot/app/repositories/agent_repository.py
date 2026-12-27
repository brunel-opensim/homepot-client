"""Repository layer for agent device and telemetry database operations."""

from datetime import datetime, timezone
from typing import Any, Iterable, List, Optional, cast

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from homepot.app.models.AnalyticsModel import DeviceMetrics
from homepot.app.schemas.device_taxonomy import resolve_device_taxonomy
from homepot.app.schemas.permissions import derive_capabilities
from homepot.models import (
    ConnectivityState,
    Device,
    DeviceStatus,
    HealthState,
    LifecycleState,
    Site,
)

# Column limits for DNA fields. Truncate defensively so older/newer agents
# cannot fail registration with a database StringDataRightTruncation error.
_MAC_ADDRESS_MAX_LEN = 17
_OS_DETAILS_MAX_LEN = 255
_IP_MAX_LEN = 45
_FIRMWARE_VERSION_MAX_LEN = 50


def _clamp(value: Optional[str], max_length: int) -> Optional[str]:
    """Return ``value`` truncated to ``max_length`` characters."""
    if value is None:
        return None
    return value[:max_length]


class AgentRepository:
    """Repository class encapsulating SQLAlchemy operations for agent workflows."""

    def __init__(self, db: Session) -> None:
        """Initialize repository with an active SQLAlchemy session."""
        self.db = db

    def get_device_by_device_id(self, device_id: str) -> Optional[Device]:
        """Return a device by business device_id, or None if it does not exist."""
        result = self.db.execute(select(Device).where(Device.device_id == device_id))
        return result.scalars().first()

    def get_site_by_site_id(self, site_id: str) -> Optional[Site]:
        """Return a site by business site_id, or None if not found."""
        result = self.db.execute(select(Site).where(Site.site_id == site_id))
        return result.scalars().first()

    def device_name_exists_in_site(self, site_pk: int, name: str) -> bool:
        """Return True if a live device in the site already uses this name.

        Matching is case-insensitive and whitespace-trimmed. Only fully
        purged (deleted) devices are excluded, so names can be reused only
        after a device is permanently removed.
        """
        # Only a fully purged (deleted) device frees its name. Unpaired
        # (soft-deleted) devices still block reuse so two devices never share
        # a name, even after one is taken offline.
        active_states = [
            LifecycleState.PENDING.value,
            LifecycleState.ACTIVE.value,
            LifecycleState.SUSPENDED.value,
            LifecycleState.UNPAIRED.value,
        ]
        result = self.db.execute(
            select(Device).where(
                Device.site_id == site_pk,
                func.lower(Device.name) == name.strip().lower(),
                Device.lifecycle_state.in_(active_states),
            )
        )
        return result.scalars().first() is not None

    def get_latest_metrics(self, device_pk: int) -> Optional[DeviceMetrics]:
        """Return the most recent telemetry entry for a device, or None."""
        result = self.db.execute(
            select(DeviceMetrics)
            .where(DeviceMetrics.device_id == device_pk)
            .order_by(desc(DeviceMetrics.timestamp), desc(DeviceMetrics.id))
            .limit(1)
        )
        return result.scalars().first()

    def get_metrics_history(self, device_pk: int, limit: int) -> List[DeviceMetrics]:
        """Return the most recent ``limit`` telemetry entries for a device.

        Results are ordered oldest-first so callers can chart a time series.
        """
        result = self.db.execute(
            select(DeviceMetrics)
            .where(DeviceMetrics.device_id == device_pk)
            .order_by(desc(DeviceMetrics.timestamp), desc(DeviceMetrics.id))
            .limit(limit)
        )
        return list(reversed(result.scalars().all()))

    def create_device(
        self,
        *,
        device_id: str,
        name: str,
        device_type: str,
        site_pk: int,
        mac_address: Optional[str],
        os_details: Optional[str],
        local_ip: Optional[str],
        wan_ip: Optional[str],
        ip_address: Optional[str] = None,
        firmware_version: Optional[str] = None,
        lifecycle_state: str = LifecycleState.ACTIVE.value,
        enrollment_method: Optional[str] = None,
        is_simulated: bool = False,
        device_role: Optional[str] = None,
    ) -> Device:
        """Create and persist a new device record."""
        role, family, mode = resolve_device_taxonomy(
            device_type, os_details, device_role
        )
        device = Device(
            device_id=device_id,
            name=name,
            device_type=device_type,
            device_role=role,
            os_family=family,
            management_mode=mode,
            site_id=site_pk,
            mac_address=_clamp(mac_address, _MAC_ADDRESS_MAX_LEN),
            os_details=_clamp(os_details, _OS_DETAILS_MAX_LEN),
            local_ip=_clamp(local_ip, _IP_MAX_LEN),
            wan_ip=_clamp(wan_ip, _IP_MAX_LEN),
            ip_address=_clamp(ip_address, _IP_MAX_LEN),
            firmware_version=_clamp(firmware_version, _FIRMWARE_VERSION_MAX_LEN),
            is_active=True,
            lifecycle_state=lifecycle_state,
            enrollment_method=enrollment_method,
            is_simulated=is_simulated,
        )
        self.db.add(device)
        self.db.commit()
        self.db.refresh(device)
        return device

    def update_device_registration(
        self,
        device: Device,
        *,
        mac_address: Optional[str],
        os_details: Optional[str],
        local_ip: Optional[str],
        wan_ip: Optional[str],
        ip_address: Optional[str] = None,
        firmware_version: Optional[str] = None,
        peripherals: Optional[dict] = None,
    ) -> Device:
        """Update device DNA fields during registration."""
        device_obj = cast(Any, device)
        device_obj.mac_address = _clamp(mac_address, _MAC_ADDRESS_MAX_LEN)
        device_obj.os_details = _clamp(os_details, _OS_DETAILS_MAX_LEN)
        device_obj.capabilities = derive_capabilities(os_details)
        role, family, mode = resolve_device_taxonomy(
            str(device_obj.device_type or "other"),
            os_details,
            cast(Optional[str], device_obj.device_role),
        )
        device_obj.device_role = role
        device_obj.os_family = family
        device_obj.management_mode = mode
        device_obj.local_ip = _clamp(local_ip, _IP_MAX_LEN)
        device_obj.wan_ip = _clamp(wan_ip, _IP_MAX_LEN)
        if ip_address is not None:
            device_obj.ip_address = _clamp(ip_address, _IP_MAX_LEN)
        if firmware_version is not None:
            device_obj.firmware_version = _clamp(
                firmware_version, _FIRMWARE_VERSION_MAX_LEN
            )
        if peripherals is not None:
            device_obj.peripherals = peripherals
        # Treat a successful registration as proof of connectivity: stamp the
        # heartbeat so the device reports online immediately instead of waiting
        # for the first heartbeat cycle.
        now = datetime.now(timezone.utc)
        device_obj.last_seen = now
        device_obj.last_heartbeat_at = now
        device_obj.status = ConnectivityState.ONLINE.value
        device_obj.health_state = HealthState.HEALTHY.value
        self.db.add(device)
        self.db.commit()
        self.db.refresh(device)
        return device

    def update_last_heartbeat(
        self, device: Device, heartbeat_at: datetime, *, online: bool = True
    ) -> Device:
        """Record a device heartbeat.

        ``online=False`` is a graceful-shutdown signal: the device is marked
        OFFLINE and its heartbeat timestamp cleared so connectivity reflects
        the offline state immediately instead of waiting out the online window.
        """
        cast(Any, device).last_seen = heartbeat_at
        if not online:
            cast(Any, device).last_heartbeat_at = None
            cast(Any, device).status = DeviceStatus.OFFLINE.value
            cast(Any, device).health_state = HealthState.ERROR.value
        else:
            cast(Any, device).last_heartbeat_at = heartbeat_at
            cast(Any, device).status = ConnectivityState.ONLINE.value
            cast(Any, device).health_state = HealthState.HEALTHY.value
        self.db.add(device)
        self.db.commit()
        self.db.refresh(device)
        return device

    def save_device(self, device: Device) -> Device:
        """Persist generic device changes and return refreshed entity."""
        self.db.add(device)
        self.db.commit()
        self.db.refresh(device)
        return device

    def save_telemetry_entry(
        self,
        *,
        device_pk: int,
        cpu_usage: float,
        memory_usage: float,
        disk_usage: float,
        timestamp: datetime,
        uptime_seconds: int | None = None,
        network_latency_ms: float | None = None,
        disk_io_bytes_s: float | None = None,
        network_download_bytes_s: float | None = None,
        network_upload_bytes_s: float | None = None,
        active_connections: int | None = None,
        wifi_signal_dbm: float | None = None,
        wifi_link_rate_mbps: float | None = None,
        battery_percent: float | None = None,
        battery_charging: bool | None = None,
        battery_soh_percent: float | None = None,
        battery_cycle_count: int | None = None,
        cpu_temp_c: float | None = None,
        system_temp_c: float | None = None,
        gpu_temp_c: float | None = None,
        cpu_speed_mhz: float | None = None,
        cpu_speed_max_mhz: float | None = None,
        av_status: str | None = None,
        av_real_time_protection: str | None = None,
        av_definitions_age_days: int | None = None,
        active_threat_count: int | None = None,
        firewall_status: str | None = None,
        agent_file_integrity: str | None = None,
        agent_file_integrity_digest: str | None = None,
        agent_file_integrity_scope: str | None = None,
        agent_file_integrity_file_count: int | None = None,
        os_security_update_age_days: int | None = None,
        disk_encryption_status: str | None = None,
        secure_boot_status: str | None = None,
        pending_reboot: str | None = None,
        pending_update_count: int | None = None,
        app_service_status: str | None = None,
        app_service_name: str | None = None,
        clock_skew_seconds: int | None = None,
        wifi_band: str | None = None,
        wifi_channel: int | None = None,
        network_interface_errors: int | None = None,
        packet_loss_percent: float | None = None,
        network_quality_status: str | None = None,
        smart_disk_status: str | None = None,
        thermal_throttling: str | None = None,
        provenance: str | None = None,
        collection_interval_seconds: int | None = None,
    ) -> DeviceMetrics:
        """Persist a single telemetry entry for a device."""
        extra: dict = {}
        if uptime_seconds is not None:
            extra["uptime_seconds"] = uptime_seconds
        if disk_io_bytes_s is not None:
            extra["disk_io_bytes_s"] = disk_io_bytes_s
        if network_download_bytes_s is not None:
            extra["network_download_bytes_s"] = network_download_bytes_s
        if network_upload_bytes_s is not None:
            extra["network_upload_bytes_s"] = network_upload_bytes_s
        if active_connections is not None:
            extra["active_connections"] = active_connections
        if wifi_signal_dbm is not None:
            extra["wifi_signal_dbm"] = wifi_signal_dbm
        if wifi_link_rate_mbps is not None:
            extra["wifi_link_rate_mbps"] = wifi_link_rate_mbps
        if battery_percent is not None:
            extra["battery_percent"] = battery_percent
        if battery_charging is not None:
            extra["battery_charging"] = battery_charging
        if battery_soh_percent is not None:
            extra["battery_soh_percent"] = battery_soh_percent
        if battery_cycle_count is not None:
            extra["battery_cycle_count"] = battery_cycle_count
        if cpu_temp_c is not None:
            extra["cpu_temp_c"] = cpu_temp_c
        if system_temp_c is not None:
            extra["system_temp_c"] = system_temp_c
        if gpu_temp_c is not None:
            extra["gpu_temp_c"] = gpu_temp_c
        if cpu_speed_mhz is not None:
            extra["cpu_speed_mhz"] = cpu_speed_mhz
        if cpu_speed_max_mhz is not None:
            extra["cpu_speed_max_mhz"] = cpu_speed_max_mhz
        if av_status is not None:
            extra["av_status"] = av_status
        if av_real_time_protection is not None:
            extra["av_real_time_protection"] = av_real_time_protection
        if av_definitions_age_days is not None:
            extra["av_definitions_age_days"] = av_definitions_age_days
        if active_threat_count is not None:
            extra["active_threat_count"] = active_threat_count
        if firewall_status is not None:
            extra["firewall_status"] = firewall_status
        if agent_file_integrity is not None:
            extra["agent_file_integrity"] = agent_file_integrity
        if agent_file_integrity_digest is not None:
            extra["agent_file_integrity_digest"] = agent_file_integrity_digest
        if agent_file_integrity_scope is not None:
            extra["agent_file_integrity_scope"] = agent_file_integrity_scope
        if agent_file_integrity_file_count is not None:
            extra["agent_file_integrity_file_count"] = agent_file_integrity_file_count
        if os_security_update_age_days is not None:
            extra["os_security_update_age_days"] = os_security_update_age_days
        if disk_encryption_status is not None:
            extra["disk_encryption_status"] = disk_encryption_status
        if secure_boot_status is not None:
            extra["secure_boot_status"] = secure_boot_status
        if pending_reboot is not None:
            extra["pending_reboot"] = pending_reboot
        if pending_update_count is not None:
            extra["pending_update_count"] = pending_update_count
        if app_service_status is not None:
            extra["app_service_status"] = app_service_status
        if app_service_name is not None:
            extra["app_service_name"] = app_service_name
        if clock_skew_seconds is not None:
            extra["clock_skew_seconds"] = clock_skew_seconds
        if wifi_band is not None:
            extra["wifi_band"] = wifi_band
        if wifi_channel is not None:
            extra["wifi_channel"] = wifi_channel
        if network_interface_errors is not None:
            extra["network_interface_errors"] = network_interface_errors
        if packet_loss_percent is not None:
            extra["packet_loss_percent"] = packet_loss_percent
        if network_quality_status is not None:
            extra["network_quality_status"] = network_quality_status
        if smart_disk_status is not None:
            extra["smart_disk_status"] = smart_disk_status
        if thermal_throttling is not None:
            extra["thermal_throttling"] = thermal_throttling
        metric = DeviceMetrics(
            device_id=device_pk,
            cpu_percent=cpu_usage,
            memory_percent=memory_usage,
            disk_percent=disk_usage,
            timestamp=timestamp,
            network_latency_ms=network_latency_ms,
            provenance=provenance,
            collection_interval_seconds=collection_interval_seconds,
            extra_metrics=extra or None,
        )
        self.db.add(metric)
        self.db.commit()
        self.db.refresh(metric)
        return metric

    def save_telemetry_bulk(
        self,
        *,
        device_pk: int,
        entries: Iterable[dict],
        provenance: str | None = None,
        collection_interval_seconds: int | None = None,
    ) -> list[DeviceMetrics]:
        """Persist multiple telemetry entries for a device."""
        metrics: list[DeviceMetrics] = []
        for entry in entries:
            extra: dict = {}
            uptime = entry.get("uptime_seconds")
            if uptime is not None:
                extra["uptime_seconds"] = uptime
            disk_io = entry.get("disk_io_bytes_s")
            if disk_io is not None:
                extra["disk_io_bytes_s"] = disk_io
            net_down = entry.get("network_download_bytes_s")
            if net_down is not None:
                extra["network_download_bytes_s"] = net_down
            net_up = entry.get("network_upload_bytes_s")
            if net_up is not None:
                extra["network_upload_bytes_s"] = net_up
            connections = entry.get("active_connections")
            if connections is not None:
                extra["active_connections"] = connections
            signal = entry.get("wifi_signal_dbm")
            if signal is not None:
                extra["wifi_signal_dbm"] = signal
            link_rate = entry.get("wifi_link_rate_mbps")
            if link_rate is not None:
                extra["wifi_link_rate_mbps"] = link_rate
            battery = entry.get("battery_percent")
            if battery is not None:
                extra["battery_percent"] = battery
            charging = entry.get("battery_charging")
            if charging is not None:
                extra["battery_charging"] = charging
            soh = entry.get("battery_soh_percent")
            if soh is not None:
                extra["battery_soh_percent"] = soh
            cycles = entry.get("battery_cycle_count")
            if cycles is not None:
                extra["battery_cycle_count"] = cycles
            cpu_temp = entry.get("cpu_temp_c")
            if cpu_temp is not None:
                extra["cpu_temp_c"] = cpu_temp
            sys_temp = entry.get("system_temp_c")
            if sys_temp is not None:
                extra["system_temp_c"] = sys_temp
            gpu_temp = entry.get("gpu_temp_c")
            if gpu_temp is not None:
                extra["gpu_temp_c"] = gpu_temp
            cpu_speed = entry.get("cpu_speed_mhz")
            if cpu_speed is not None:
                extra["cpu_speed_mhz"] = cpu_speed
            cpu_max = entry.get("cpu_speed_max_mhz")
            if cpu_max is not None:
                extra["cpu_speed_max_mhz"] = cpu_max
            for security_key in (
                "av_status",
                "av_real_time_protection",
                "av_definitions_age_days",
                "active_threat_count",
                "firewall_status",
                "agent_file_integrity",
                "agent_file_integrity_digest",
                "agent_file_integrity_scope",
                "agent_file_integrity_file_count",
                "os_security_update_age_days",
                "disk_encryption_status",
                "secure_boot_status",
                "pending_reboot",
                "pending_update_count",
                "app_service_status",
                "app_service_name",
                "clock_skew_seconds",
                "wifi_band",
                "wifi_channel",
                "network_interface_errors",
                "packet_loss_percent",
                "network_quality_status",
                "smart_disk_status",
                "thermal_throttling",
            ):
                security_value = entry.get(security_key)
                if security_value is not None:
                    extra[security_key] = security_value
            metric = DeviceMetrics(
                device_id=device_pk,
                cpu_percent=entry["cpu_usage"],
                memory_percent=entry["memory_usage"],
                disk_percent=entry["disk_usage"],
                timestamp=entry["timestamp"],
                network_latency_ms=entry.get("network_latency_ms"),
                provenance=provenance,
                collection_interval_seconds=collection_interval_seconds,
                extra_metrics=extra or None,
            )
            metrics.append(metric)

        self.db.add_all(metrics)
        self.db.commit()

        for metric in metrics:
            self.db.refresh(metric)

        return metrics
