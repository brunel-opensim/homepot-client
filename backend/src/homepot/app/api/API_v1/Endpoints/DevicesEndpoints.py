"""API endpoints for managing Device in the HomePot system."""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Dict, List, Optional, cast
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials
import jwt
from pydantic import BaseModel, ConfigDict
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session as SASession
from sqlalchemy.orm import joinedload

from homepot.app.ai_ops.anomaly_scan import device_monitoring_active
from homepot.app.auth_utils import (
    ALGORITHM,
    COOKIE_NAME,
    SECRET_KEY,
    UserDict,
    api_key_header,
    authenticate_device_credentials,
    device_id_header,
    get_current_device,
    get_readable_site_ids,
    require_user,
    security,
    verify_device_belongs_to_user,
    verify_site_access_for_user,
)
from homepot.app.models import AnalyticsModel as analytics_models
from homepot.app.schemas.permissions import (
    ALL_PERMISSION_KEYS,
    os_family,
    resolve_capabilities,
)
from homepot.app.utils.os_eol import os_eol_info
from homepot.audit import AuditEventType, get_audit_logger
from homepot.canonical_ids import generate_device_id
from homepot.client import HomepotClient
from homepot.config import get_settings
from homepot.database import get_database_service, get_db
from homepot.error_logger import log_error
from homepot.models import (
    AuditLog,
    CommandStatus,
    ConnectivityState,
    Device,
    DeviceAssignment,
    DeviceCommand,
    DeviceCredential,
    DeviceLifecycleEvent,
    DeviceStatus,
    HealthState,
    Job,
    LifecycleEpoch,
    LifecycleState,
    Site,
    User,
)

client_instance: Optional[HomepotClient] = None

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

#: How long (minutes) an operator's "Remove from Dashboard" suppresses the
#: anomaly scan from auto re-pinning the device. Manually re-adding clears it.
MONITOR_DISMISS_MINUTES = 30


def _peripheral_health_status(peripherals: Any) -> str:
    """Return healthy/degraded/unknown from a device's peripheral map."""
    if not isinstance(peripherals, dict) or not peripherals:
        return "unknown"
    statuses = []
    for items in peripherals.values():
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                statuses.append(str(item.get("status") or "").lower())
    if not statuses:
        return "unknown"
    if any(s in {"error", "offline", "failed"} for s in statuses):
        return "degraded"
    return "healthy"


def _peripheral_error_count(peripherals: Any) -> int:
    """Count peripherals reporting an error/offline state."""
    if not isinstance(peripherals, dict) or not peripherals:
        return 0
    count = 0
    for items in peripherals.values():
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and str(item.get("status") or "").lower() in {
                "error",
                "offline",
                "failed",
            }:
                count += 1
    return count


def _compute_connectivity(device: Device) -> str:
    """Return online/offline/unknown based on heartbeat recency.

    A device that is not in the ``active`` lifecycle (pending, suspended,
    unpaired) is never online — it cannot heartbeat its way back after being
    suspended or unpaired. A device explicitly marked OFFLINE (graceful
    shutdown heartbeat) is reported offline immediately instead of waiting out
    the online window, which comes from the configured
    ``device_offline_threshold`` (default 300s).
    """
    if device.lifecycle_state != LifecycleState.ACTIVE.value:
        return ConnectivityState.OFFLINE.value
    if device.status == DeviceStatus.OFFLINE.value:
        return ConnectivityState.OFFLINE.value
    if not device.last_heartbeat_at:
        return ConnectivityState.UNKNOWN.value
    heartbeat = device.last_heartbeat_at
    if heartbeat.tzinfo is None:
        heartbeat = heartbeat.replace(tzinfo=timezone.utc)
    delta_seconds = (datetime.now(timezone.utc) - heartbeat).total_seconds()
    reconnecting_after = get_settings().devices.device_reconnecting_after_seconds
    offline_threshold = get_settings().devices.device_offline_threshold
    if delta_seconds <= reconnecting_after:
        return ConnectivityState.ONLINE.value
    if delta_seconds <= offline_threshold:
        return ConnectivityState.CONNECTING.value
    return ConnectivityState.OFFLINE.value


def _device_role_view(device: Device) -> str:
    """Return the device role with a legacy fallback for pre-taxonomy rows."""
    from homepot.app.schemas.device_taxonomy import legacy_role

    role = str(device.device_role or "")
    if role:
        return role
    return legacy_role(str(device.device_type or "other"))


def _device_management_mode_view(device: Device) -> str:
    """Return the management mode with a legacy fallback for pre-taxonomy rows."""
    from homepot.app.schemas.device_taxonomy import resolve_management_mode

    mode = str(device.management_mode or "")
    if mode:
        return mode
    family = cast(
        Optional[str],
        os_family(cast(Optional[str], device.os_details)) or device.os_family,
    )
    return resolve_management_mode(_device_role_view(device), family)


def _device_capabilities_view(device: Device) -> Dict[str, bool]:
    """Return authoritative device capabilities for the Dashboard.

    Known OS families are derived from ``os_details`` so older stored maps
    cannot keep ``root_access`` on Android or omit ``manage_access``. Stored
    values are only a fallback when the OS is unknown.
    """
    stored: Optional[Dict[str, bool]] = (
        cast(Dict[str, bool], device.capabilities)
        if isinstance(device.capabilities, dict)
        else None
    )
    return resolve_capabilities(cast(Optional[str], device.os_details), stored)


router = APIRouter()


class CreateDeviceRequest(BaseModel):
    """Request model for creating a new device."""

    site_id: str
    device_id: str
    name: str
    device_type: str
    device_role: Optional[str] = None
    ip_address: Optional[str] = None
    mac_address: Optional[str] = None
    os_details: Optional[str] = None
    firmware_version: Optional[str] = None
    enrollment_method: Optional[str] = "pre-provisioned"
    enrollment_token: Optional[str] = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "site_id": "site-123",
                "device_id": "pos-001",
                "name": "Main POS Terminal",
                "device_type": "pos_terminal",
                "device_role": "pos",
                "ip_address": "192.168.1.100",
                "mac_address": "00:11:22:33:44:55",
                "firmware_version": "1.0.0",
                "enrollment_method": "pre-provisioned",
                "enrollment_token": "secr3t-token",
            }
        }
    )


class UpdateDeviceRequest(BaseModel):
    """Request model for updating an existing device."""

    name: Optional[str] = None
    device_type: Optional[str] = None
    device_role: Optional[str] = None
    ip_address: Optional[str] = None
    mac_address: Optional[str] = None
    firmware_version: Optional[str] = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "Updated POS Terminal",
                "device_type": "pos_terminal",
                "device_role": "pos",
                "ip_address": "192.168.1.101",
                "mac_address": "00:11:22:33:44:55",
                "firmware_version": "1.0.1",
            }
        }
    )


@router.post("/device", tags=["Devices"])
async def create_device(
    device_request: CreateDeviceRequest,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Create a new device."""
    try:
        # Verify user has access to the target site
        verify_site_access_for_user(
            cast(
                User, db.query(User).filter(User.email == current_user["email"]).first()
            ),
            device_request.site_id,
            db,
            minimum_role="manager",
        )

        db_service = await get_database_service()

        # Generate a canonical device ID server-side (client-supplied IDs are
        # ignored, mirroring the canonical SITE-XXXX-XXXX site IDs).
        device_id = generate_device_id()
        while await db_service.get_device_by_device_id(device_id):
            device_id = generate_device_id()

        # Verify site exists
        site = await db_service.get_site_by_site_id(device_request.site_id)
        if not site:
            raise HTTPException(
                status_code=404, detail=f"Site {device_request.site_id} not found"
            )

        # Create device
        device = await db_service.create_device(
            device_id=device_id,
            name=device_request.name,
            device_type=device_request.device_type,
            device_role=device_request.device_role,
            site_id=int(site.id),
            ip_address=device_request.ip_address,
            config={
                "mac_address": device_request.mac_address,
                "os_details": device_request.os_details,
                "firmware_version": device_request.firmware_version,
            },
        )

        # Log audit event
        audit_logger = get_audit_logger()
        await audit_logger.log_event(
            AuditEventType.DEVICE_CREATED,
            f"Device '{device.name}' registered with ID {device.device_id}",
            site_id=int(site.id),
            device_id=int(device.id),
            new_values={
                "device_id": str(device.device_id),
                "name": str(device.name),
                "site_id": str(device.site_id),
                "type": str(device.device_type),
            },
        )

        return {
            "message": "Device created successfully",
            "device_id": device.device_id,
            "name": device.name,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create device: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to create device. Please check server logs."
        )


@router.post("/sites/{site_id}/devices", tags=["Devices"])
async def register_device_to_site(
    site_id: str,
    device_request: CreateDeviceRequest,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Register a device to a specific site with enrollment logic."""
    try:
        # Verify user has operator-level access to the site
        verify_site_access_for_user(
            cast(
                User, db.query(User).filter(User.email == current_user["email"]).first()
            ),
            site_id,
            db,
            minimum_role="manager",
        )

        db_service = await get_database_service()

        if site_id != device_request.site_id:
            raise HTTPException(
                status_code=400, detail="Site ID in URL must match payload"
            )

        # Verify site exists
        site = await db_service.get_site_by_site_id(site_id)
        if not site:
            raise HTTPException(status_code=404, detail=f"Site {site_id} not found")

        # Handle claiming pre-provisioned devices
        if device_request.enrollment_method == "pre-provisioned":
            existing_device = await db_service.get_device_by_device_id(
                device_request.device_id
            )
            if existing_device:
                # Update status and enrollment info
                existing_device.status = "online"  # type: ignore
                existing_device.enrollment_method = "pre-provisioned"  # type: ignore
                if device_request.ip_address:
                    existing_device.ip_address = device_request.ip_address  # type: ignore
                async with db_service.get_session() as session:
                    session.add(existing_device)
                    await session.commit()
                return {
                    "message": "Device claimed successfully",
                    "device_id": device_request.device_id,
                }

        # Otherwise verify device doesn't exist to create it
        existing_device = await db_service.get_device_by_device_id(
            device_request.device_id
        )
        if existing_device:
            raise HTTPException(
                status_code=409,
                detail=f"Device {device_request.device_id} already exists",
            )

        # Enforce per-site device-name uniqueness (only purged devices free a name)
        if getattr(device_request, "name", None):
            from homepot.app.repositories.agent_repository import AgentRepository

            sync_repo = AgentRepository(db)
            if sync_repo.device_name_exists_in_site(int(site.id), device_request.name):
                raise HTTPException(
                    status_code=409,
                    detail=f"Device name '{device_request.name}' is already in use in site '{site_id}'.",
                )

        # Create new device using db_service
        device = await db_service.create_device(
            device_id=device_request.device_id,
            name=device_request.name,
            device_type=device_request.device_type,
            device_role=device_request.device_role,
            site_id=int(site.id),  # type: ignore
            ip_address=device_request.ip_address,
        )

        # Add the additional enrollment properties that create_device doesn't map directly
        device.mac_address = device_request.mac_address  # type: ignore
        # Normalise OS details: capitalise known lowercase family names so the
        # Dashboard never displays a raw lowercase token like "windows".
        _os = device_request.os_details
        if _os and _os.lower() in ("windows", "linux", "macos", "android", "ios"):
            _os = _os.capitalize()
        device.os_details = _os  # type: ignore
        device.firmware_version = device_request.firmware_version  # type: ignore
        device.enrollment_method = device_request.enrollment_method  # type: ignore
        device.enrollment_token = device_request.enrollment_token  # type: ignore
        device.status = "online"  # type: ignore

        # Re-derive the taxonomy now that os_details is finalised.
        from homepot.app.schemas.device_taxonomy import resolve_device_taxonomy

        role, family, mode = resolve_device_taxonomy(
            str(device.device_type),
            cast(Optional[str], device.os_details),
            device_request.device_role,
        )
        device.device_role = role  # type: ignore
        device.os_family = family  # type: ignore
        device.management_mode = mode  # type: ignore

        async with db_service.get_session() as session:
            session.add(device)
            await session.commit()

        return {
            "message": "Device registered successfully",
            "device_id": device.device_id,
            "site_id": site.site_id,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            "Error registering device to site %s: %s", site_id, e, exc_info=True
        )
        raise HTTPException(status_code=500, detail="Failed to register device")


@router.get("/device", tags=["Devices"])
async def list_device(
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, List[Dict]]:
    """List all devices (scoped to user's accessible sites)."""
    try:
        current_db_user = (
            db.query(User).filter(User.email == current_user["email"]).first()
        )
        if not current_db_user:
            raise HTTPException(status_code=403, detail="User not found")
        db_user: User = current_db_user  # type: ignore[assignment]

        db_service = await get_database_service()

        async with db_service.get_session() as session:
            # Suspended devices stay visible so an operator can open the
            # detail page and resume them; unpaired devices remain hidden.
            query = (
                select(Device)
                .options(joinedload(Device.site), joinedload(Device.credentials))
                .where(
                    or_(
                        Device.is_active.is_(True),
                        Device.lifecycle_state == LifecycleState.SUSPENDED.value,
                    )
                )
            )

            # Non-admin users only see devices in their accessible sites. Read
            # visibility uses get_readable_site_ids so accounts with no
            # membership at all can still see the fleet (see that helper);
            # mutation endpoints keep the stricter get_accessible_site_ids.
            if not db_user.is_admin:
                readable_site_ids = get_readable_site_ids(db_user, db)
                if readable_site_ids is not None:
                    query = query.where(Device.site_id.in_(readable_site_ids))

            query = query.order_by(Device.created_at.desc())
            result = await session.execute(query)
            devices = result.unique().scalars().all()

            device_list = []
            for device in devices:
                device_list.append(
                    {
                        "site_id": device.site.site_id,
                        "site_name": device.site.name if device.site else None,
                        "device_id": device.device_id,
                        "name": device.name,
                        "device_type": device.device_type,
                        "os_details": device.os_details,
                        "lifecycle_state": device.lifecycle_state,
                        "connectivity_state": _compute_connectivity(device),
                        "health_state": device.health_state
                        or HealthState.UNKNOWN.value,
                        "status": device.status,
                        "ip_address": device.ip_address,
                        "last_heartbeat_at": (
                            device.last_heartbeat_at.isoformat()
                            if device.last_heartbeat_at
                            else None
                        ),
                        "agent_uptime_seconds": device.agent_uptime_seconds,
                        "agent_restart_count": device.agent_restart_count,
                        "credential_status": (
                            "active"
                            if any(c.is_active for c in (device.credentials or []))
                            else "inactive"
                        ),
                        "is_monitored": device.is_monitored,
                        "monitor_dismissed_until": (
                            device.monitor_dismissed_until.isoformat()
                            if device.monitor_dismissed_until
                            else None
                        ),
                        "is_simulated": device.is_simulated,
                        "enrollment_method": (
                            device.enrollment_method or "pre-provisioned"
                        ),
                        "device_source": (
                            device.config.get("device_source")
                            if device.config
                            else None
                        ),
                        "agent_version": (
                            device.config.get("agent_version")
                            if device.config
                            else None
                        ),
                        "created_at": (
                            device.created_at.isoformat() if device.created_at else None
                        ),
                    }
                )

            return {"devices": device_list}

    except Exception as e:
        logger.error(f"Failed to list device: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to list device. Please check server logs."
        )


@router.get("/device/{device_id}", tags=["Devices"])
async def get_device(
    device_id: str,
    request: Request,
    db: SASession = Depends(get_db),
    api_key: Optional[str] = Depends(api_key_header),
    device_id_header_val: Optional[str] = Depends(device_id_header),
    bearer_creds: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> Dict[str, Any]:
    """Get a specific Device by device_id.

    Authentication modes (checked in order):
    1. **Device credentials**: ``X-Device-ID`` + ``X-API-Key`` headers.
       The device can only read its own record.
    2. **Operator JWT**: ``access_token`` httpOnly cookie (set at login).
    3. **Operator JWT**: ``Authorization: Bearer <token>`` header.
       Requires viewer-level access on the device's site.

    When device credentials are present, they take precedence.
    """
    try:
        # Device-credential auth (sync, quick check before async query)
        device_cred_auth: Optional[Device] = None
        if api_key and device_id_header_val:
            device_cred_auth = authenticate_device_credentials(
                db, device_id_header_val, api_key
            )
            if device_cred_auth.device_id != device_id:
                raise HTTPException(
                    status_code=403,
                    detail="Device can only read its own record",
                )

        db_service = await get_database_service()
        async with db_service.get_session() as session:
            result = await session.execute(
                select(Device)
                .options(joinedload(Device.site), joinedload(Device.credentials))
                .where(Device.device_id == device_id)
            )
            device = result.unique().scalar_one_or_none()

            if not device:
                raise HTTPException(
                    status_code=404, detail=f"Device '{device_id}' not found"
                )

            # JWT auth (only when device credentials were not used)
            if not device_cred_auth:
                # Try httpOnly cookie first, then Authorization header
                token: Optional[str] = request.cookies.get(COOKIE_NAME)
                if not token and bearer_creds:
                    token = bearer_creds.credentials

                if token:
                    try:
                        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
                        email = payload.get("sub")
                        if not email:
                            raise HTTPException(
                                status_code=401,
                                detail="Invalid token: no email",
                            )
                    except jwt.PyJWTError:
                        raise HTTPException(
                            status_code=401,
                            detail="Invalid or expired token",
                        )
                    db_user = cast(
                        User,
                        db.query(User).filter(User.email == email).first(),
                    )
                    if not db_user:
                        raise HTTPException(status_code=403, detail="User not found")
                    verify_device_belongs_to_user(
                        db_user, device, db, unified_fleet_access=True
                    )
                else:
                    raise HTTPException(
                        status_code=401,
                        detail=(
                            "Authentication required — "
                            "provide device credentials or operator JWT"
                        ),
                    )

            return {
                "site_id": device.site.site_id,
                "site_name": device.site.name if device.site else "Unknown Site",
                "device_id": device.device_id,
                "name": device.name,
                "device_type": device.device_type,
                "lifecycle_state": device.lifecycle_state,
                "connectivity_state": _compute_connectivity(device),
                "health_state": device.health_state or HealthState.UNKNOWN.value,
                "status": device.status,
                "ip_address": device.ip_address or "N/A",
                "mac_address": device.mac_address
                or (device.config.get("mac_address") if device.config else "N/A"),
                "local_ip": device.local_ip
                or (device.config.get("local_ip") if device.config else "N/A"),
                "hostname": (
                    device.hostname
                    or (device.config.get("hostname") if device.config else None)
                    or "N/A"
                ),
                "hardware": (device.config.get("hardware") if device.config else None),
                "wan_ip": device.wan_ip
                or (device.config.get("wan_ip") if device.config else "N/A"),
                "os_details": device.os_details
                or (device.config.get("os_details") if device.config else "N/A"),
                "os_family": os_family(
                    device.config.get("os")
                    if device.config and isinstance(device.config, dict)
                    else None
                )
                or os_family(cast(Optional[str], device.os_details)),
                "device_role": _device_role_view(device),
                "management_mode": _device_management_mode_view(device),
                "firmware_version": device.firmware_version
                or (device.config.get("firmware_version") if device.config else "N/A"),
                "peripherals": device.peripherals,
                "last_seen": device.last_seen.isoformat() if device.last_seen else None,
                "last_heartbeat_at": (
                    device.last_heartbeat_at.isoformat()
                    if device.last_heartbeat_at
                    else None
                ),
                "agent_uptime_seconds": device.agent_uptime_seconds,
                "agent_restart_count": device.agent_restart_count,
                "task_health": (
                    device.config.get("task_health") if device.config else None
                ),
                "last_offline_reason": (
                    device.config.get("last_offline_reason") if device.config else None
                ),
                "credential_status": (
                    "active"
                    if any(c.is_active for c in (device.credentials or []))
                    else "inactive"
                ),
                "os_eol_status": os_eol_info(
                    device.os_details
                    if isinstance(device.os_details, str)
                    else (
                        device.config.get("os_details")
                        if isinstance(device.config, dict)
                        else None
                    )
                )[0],
                "os_eol_date": os_eol_info(
                    device.os_details
                    if isinstance(device.os_details, str)
                    else (
                        device.config.get("os_details")
                        if isinstance(device.config, dict)
                        else None
                    )
                )[1],
                "peripheral_health_status": _peripheral_health_status(
                    device.peripherals
                ),
                "peripheral_error_count": _peripheral_error_count(device.peripherals),
                "credential_expires_at": (
                    next(
                        (
                            c.expires_at.isoformat()
                            for c in (device.credentials or [])
                            if c.is_active and c.expires_at
                        ),
                        None,
                    )
                ),
                "device_permissions": device.device_permissions
                or {key: False for key in ALL_PERMISSION_KEYS},
                "capabilities": _device_capabilities_view(device),
                "is_monitored": device.is_monitored,
                "monitor_dismissed_until": (
                    device.monitor_dismissed_until.isoformat()
                    if device.monitor_dismissed_until
                    else None
                ),
                "monitoring_active": await device_monitoring_active(session, device),
                "is_simulated": device.is_simulated,
                "enrollment_method": device.enrollment_method or "pre-provisioned",
                "device_source": (
                    device.config.get("device_source") if device.config else None
                ),
                "agent_version": (
                    device.config.get("agent_version") if device.config else None
                ),
                "push_channel": device.push_channel,
                "push_token": device.push_token,
                "created_at": (
                    device.created_at.isoformat() if device.created_at else None
                ),
                "updated_at": (
                    device.updated_at.isoformat() if device.updated_at else None
                ),
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get Device {device_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to get Device. Please check server logs."
        )


@router.get("/device/{device_id}/credentials", tags=["Devices"])
async def get_device_credentials(
    device_id: str,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Return credential history for a device (without secrets)."""
    try:
        db_service = await get_database_service()
        device = await db_service.get_device_by_device_id(device_id)
        if not device:
            raise HTTPException(
                status_code=404, detail=f"Device '{device_id}' not found"
            )
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        verify_device_belongs_to_user(db_user, device, db, unified_fleet_access=True)

        return {
            "device_id": device.device_id,
            "credentials": [
                {
                    "credential_id": c.credential_id,
                    "is_active": c.is_active,
                    "created_at": c.created_at.isoformat() if c.created_at else None,
                    "rotated_at": c.rotated_at.isoformat() if c.rotated_at else None,
                    "revoked_at": c.revoked_at.isoformat() if c.revoked_at else None,
                }
                for c in (device.credentials or [])
            ],
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Failed to get credentials for Device {device_id}: {e}", exc_info=True
        )
        raise HTTPException(
            status_code=500,
            detail="Failed to get device credentials. Please check server logs.",
        )


@router.put("/device/{device_id}", tags=["Devices"])
async def update_device(
    device_id: str,
    device_request: UpdateDeviceRequest,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Update an existing device."""
    try:
        current_db_user = (
            db.query(User).filter(User.email == current_user["email"]).first()
        )
        if not current_db_user:
            raise HTTPException(status_code=403, detail="User not found")
        db_user: User = current_db_user  # type: ignore[assignment]
        db_service = await get_database_service()

        # Verify access to the device before updating
        existing = await db_service.get_device_by_device_id(device_id)
        if not existing:
            raise HTTPException(
                status_code=404, detail=f"Device '{device_id}' not found"
            )
        verify_device_belongs_to_user(
            db_user, existing, db, minimum_role="manager", unified_fleet_access=True
        )

        # Prepare config update
        config_update = {}
        if device_request.mac_address:
            config_update["mac_address"] = device_request.mac_address
        if device_request.firmware_version:
            config_update["firmware_version"] = device_request.firmware_version

        # Update device
        updated_device = await db_service.update_device(
            device_id=device_id,
            name=device_request.name,
            device_type=device_request.device_type,
            device_role=device_request.device_role,
            ip_address=device_request.ip_address,
            config=config_update if config_update else None,
        )
        if not updated_device:
            raise HTTPException(status_code=500, detail="Failed to update device")

        # Get site for audit logging (need integer ID)
        site_pk = int(updated_device.site_id)

        # Log audit event
        audit_logger = get_audit_logger()
        await audit_logger.log_event(
            AuditEventType.DEVICE_UPDATED,
            f"Device '{updated_device.name}' updated",
            device_id=int(updated_device.id),
            site_id=site_pk,
            new_values={
                "name": str(updated_device.name),
                "type": str(updated_device.device_type),
                "ip": str(updated_device.ip_address),
            },
        )

        return {
            "message": "Device updated successfully",
            "device_id": updated_device.device_id,
            "name": updated_device.name,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update device {device_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to update device. Please check server logs."
        )


@router.delete("/device/{device_id}", tags=["Devices"])
async def delete_device(
    device_id: str,
    mode: str = Query(
        "purge",
        pattern="^(purge)$",
        description="Only 'purge' is supported; archive was removed in favour of unpair.",
    ),
    confirm: bool = Query(False, description="Required for purge (permanent deletion)"),
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Purge a device permanently.

    Permanently deletes the device and ALL its associated data (telemetry,
    commands, history). Destructive and irreversible; requires ``confirm=true``.

    This endpoint no longer supports an ``archive`` mode (passing one is
    rejected). Soft-delete is the *unpair* lifecycle transition:

    - ``POST /device/{device_id}/retire`` — operator-initiated unpair
    - ``POST /device/{device_id}/unpair`` — device-initiated (self) unpair

    Unpair first, then purge, for a safe reversible-then-permanent workflow.

    Requires operator-level access on the device's site.
    """
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        db_service = await get_database_service()

        device = await db_service.get_device_by_device_id(
            device_id, include_unpaired=True
        )
        if not device:
            raise HTTPException(
                status_code=404, detail=f"Device '{device_id}' not found"
            )
        # Authorise before validating the destructive confirmation so an
        # unauthorised caller gets 403 (not a hint that the device exists).
        verify_device_belongs_to_user(
            db_user, device, db, minimum_role="manager", unified_fleet_access=True
        )

        if not confirm:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Purge requires confirm=true (it permanently deletes the "
                    "device and all associated data)."
                ),
            )

        success = await db_service.purge_device(device_id)

        if not success:
            raise HTTPException(
                status_code=404, detail=f"Device '{device_id}' not found"
            )

        return {"message": f"Device '{device_id}' purged successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to purge device {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


class UnpairDeviceRequest(BaseModel):
    """Request model for explicitly unpairing a device."""

    reason: Optional[str] = None
    idempotency_key: Optional[str] = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "reason": "Hardware refresh at store #42",
                "idempotency_key": "unpair-abc123-20260720",
            }
        }
    )


@router.post("/device/{device_id}/unpair", tags=["Devices"])
async def unpair_device(
    device_id: str,
    payload: UnpairDeviceRequest,
    request: Request,
    db: SASession = Depends(get_db),
    current_device: Device = Depends(get_current_device),
) -> Dict[str, Any]:
    """Explicitly unpair a device.

    Device-initiated: the device authenticates with its own API key/ID (as the
    User App does) and unpairs itself. It may only unpair its own record.

    Validates the current lifecycle state, supports idempotency, revokes
    credentials and commands, transitions the device to ``unpaired`` state, and
    produces a complete audit event.

    Idempotency
    -----------
    Pass an ``idempotency_key`` in the request body.  If an unpair
    audit log already exists for this device with the same key, the
    endpoint returns the previously-completed result without re-applying
    side-effects.
    """
    try:
        # A device may only unpair itself.
        if current_device.device_id != device_id:
            raise HTTPException(
                status_code=403,
                detail="A device may only unpair its own record",
            )
        db_service = await get_database_service()

        # Look up the device
        device = await db_service.get_device_by_device_id(device_id)
        if not device:
            raise HTTPException(
                status_code=404, detail=f"Device '{device_id}' not found"
            )

        # ----- Idempotency check -----
        if payload.idempotency_key:
            async with db_service.get_session() as session:
                existing = await session.execute(
                    select(AuditLog).where(
                        AuditLog.device_id == device.id,
                        AuditLog.event_type == "device_unpaired",
                        AuditLog.event_metadata["idempotency_key"].as_string()
                        == payload.idempotency_key,
                    )
                )
                if existing.scalars().first():
                    logger.info(
                        "Idempotent unpair request for device=%s key=%s",
                        device_id,
                        payload.idempotency_key,
                    )
                    return {
                        "status": "success",
                        "message": f"Device '{device_id}' already unpaired",
                        "device_id": device_id,
                        "lifecycle_state": device.lifecycle_state,
                        "connectivity_state": _compute_connectivity(device),
                        "disconnected_at": (
                            device.updated_at.isoformat() if device.updated_at else None
                        ),
                    }

        # ----- Lifecycle validation -----
        current_lifecycle = device.lifecycle_state
        allowed = (
            LifecycleState.ACTIVE.value,
            LifecycleState.SUSPENDED.value,
            # Allow re-unpair if somehow stuck in a transitional state
        )
        if current_lifecycle not in allowed:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Device lifecycle state is '{current_lifecycle}'; "
                    "only 'active' or 'suspended' devices may be unpaired"
                ),
            )

        if current_lifecycle == LifecycleState.UNPAIRED.value:
            return {
                "status": "success",
                "message": f"Device '{device_id}' is already unpaired",
                "device_id": device_id,
                "lifecycle_state": device.lifecycle_state,
                "connectivity_state": _compute_connectivity(device),
                "disconnected_at": (
                    device.updated_at.isoformat() if device.updated_at else None
                ),
            }

        now = await _apply_unpair_transition(
            db_service,
            device,
            reason=payload.reason,
            idempotency_key=payload.idempotency_key,
            triggered_by_user_id=None,
            audit_description=(
                f"Device '{device.name}' ({device.device_id}) unpaired by "
                "the device itself (self-unpair)"
            ),
            audit_event_metadata={
                "idempotency_key": payload.idempotency_key,
                "unpair_endpoint": "POST /device/{device_id}/unpair",
            },
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )

        logger.info(
            "Device unpaired: %s by %s (reason=%s)",
            device_id,
            "device-self",
            payload.reason,
        )

        return {
            "status": "success",
            "message": f"Device '{device_id}' unpaired successfully",
            "device_id": device_id,
            "lifecycle_state": LifecycleState.UNPAIRED.value,
            "connectivity_state": _compute_connectivity(device),
            "disconnected_at": now.isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to unpair device {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ---------------------------------------------------------------------------
# Shared helpers for lifecycle transitions
# ---------------------------------------------------------------------------


async def _record_lifecycle_event(
    db_service: Any,
    device: Device,
    from_state: Optional[str],
    to_state: str,
    triggered_by_user_id: Optional[int] = None,
    reason: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    epoch_id: Optional[int] = None,
) -> None:
    """Persist a DeviceLifecycleEvent row."""
    async with db_service.get_session() as session:
        event = DeviceLifecycleEvent(
            event_id=str(uuid.uuid4()),
            device_id=device.id,
            epoch_id=epoch_id,
            from_state=from_state,
            to_state=to_state,
            triggered_by_user_id=triggered_by_user_id,
            reason=reason,
            idempotency_key=idempotency_key,
        )
        session.add(event)
        await session.commit()


async def _apply_unpair_transition(
    db_service: Any,
    device: Device,
    *,
    reason: Optional[str],
    idempotency_key: Optional[str],
    triggered_by_user_id: Optional[int],
    audit_description: str,
    audit_event_metadata: Dict[str, Any],
    ip_address: Optional[str],
    user_agent: Optional[str],
) -> datetime:
    """Apply the soft-unpair transition and all of its side effects.

    Shared by the device-initiated (``POST /device/{id}/unpair``) and
    operator-initiated (``POST /device/{id}/retire``) endpoints so there is a
    single soft-unpair code path.

    Side effects, in order:
      1. persist the lifecycle change (``unpaired`` / inactive / no API key),
      2. revoke active credentials and expire outstanding commands,
      3. close the open lifecycle epoch,
      4. record the lifecycle event and the audit entry.

    Credentials are revoked *after* the device is persisted. The caller holds a
    detached Device whose eagerly-loaded ``credentials`` collection still
    contains the pre-revocation rows; persisting after revoking would cascade
    those stale rows back and silently re-activate the credentials.

    Returns the UTC timestamp of the transition.
    """
    now = datetime.now(timezone.utc)
    # Alert.resolved_at is a timezone-naive DateTime column; asyncpg rejects an
    # aware value for it even though the other timestamps are timezone-aware.
    naive_now = now.replace(tzinfo=None)
    raw_lifecycle = device.lifecycle_state
    previous_lifecycle = (
        raw_lifecycle.value
        if isinstance(raw_lifecycle, LifecycleState)
        else str(raw_lifecycle)
    )
    previous_active = bool(device.is_active)

    # ----- Update device -----
    device.lifecycle_state = LifecycleState.UNPAIRED.value  # type: ignore[assignment]
    device.is_active = False  # type: ignore[assignment]
    device.api_key_hash = None  # type: ignore[assignment]
    device.status = DeviceStatus.OFFLINE.value  # type: ignore[assignment]
    # Revoke any owner-granted permissions so a re-enrolled device starts with
    # a clean consent state (no inherited monitor/manage grants).
    device.device_permissions = None  # type: ignore[assignment]
    await db_service.persist_device(device)

    # ----- Revoke credentials -----
    async with db_service.get_session() as session:
        cred_result = await session.execute(
            select(DeviceCredential).where(
                DeviceCredential.device_id == device.id,
                DeviceCredential.is_active,
            )
        )
        for cred in cred_result.scalars().all():
            cred.is_active = False  # type: ignore[assignment]
            cred.revoked_at = now  # type: ignore[assignment]

    # ----- Expire outstanding commands -----
    async with db_service.get_session() as session:
        cmd_result = await session.execute(
            select(DeviceCommand).where(
                DeviceCommand.device_id == device.id,
                DeviceCommand.status.in_(
                    [CommandStatus.PENDING.value, CommandStatus.SENT.value]
                ),
            )
        )
        for cmd in cmd_result.scalars().all():
            cmd.status = CommandStatus.EXPIRED.value  # type: ignore[assignment]

    # ----- Resolve active alerts -----
    # A device that is unpaired leaves the active fleet, so its still-active
    # alerts would otherwise surface as "Unknown Device" (the anomaly feed only
    # maps active devices). Auto-resolve them as part of the unpair side
    # effects.
    async with db_service.get_session() as session:
        alert_result = await session.execute(
            select(analytics_models.Alert).where(
                analytics_models.Alert.device_id == device.device_id,
                analytics_models.Alert.status == "active",
            )
        )
        for alert in alert_result.scalars().all():
            alert.status = "resolved"  # type: ignore[assignment]
            alert.resolved_at = naive_now  # type: ignore[assignment]
            alert.resolved_by = "system:unpair"  # type: ignore[assignment]
            alert.resolution_notes = "Device unpaired"  # type: ignore[assignment]

    # ----- Close the current lifecycle epoch if open -----
    if device.lifecycle_epoch_id:
        async with db_service.get_session() as session:
            epoch_result = await session.execute(
                select(LifecycleEpoch).where(
                    LifecycleEpoch.id == device.lifecycle_epoch_id
                )
            )
            epoch = epoch_result.scalars().first()
            if epoch and not epoch.ended_at:
                epoch.ended_at = now  # type: ignore[assignment]

    # ----- Lifecycle event + audit -----
    await _record_lifecycle_event(
        db_service,
        device,
        from_state=previous_lifecycle,
        to_state=LifecycleState.UNPAIRED.value,
        triggered_by_user_id=triggered_by_user_id,
        reason=reason,
        idempotency_key=idempotency_key,
    )

    audit_logger = get_audit_logger()
    await audit_logger.log_event(
        AuditEventType.DEVICE_UNPAIRED,
        audit_description + (f" — {reason}" if reason else ""),
        device_id=int(device.id),
        site_id=int(device.site_id) if device.site_id else None,
        user_id=triggered_by_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        old_values={
            "lifecycle_state": previous_lifecycle,
            "is_active": previous_active,
        },
        new_values={
            "lifecycle_state": LifecycleState.UNPAIRED.value,
            "is_active": False,
            "reason": reason,
        },
        event_metadata=audit_event_metadata,
    )

    return now


class LifecycleTransitionRequest(BaseModel):
    """Request body for lifecycle-state transitions."""

    reason: Optional[str] = None
    idempotency_key: Optional[str] = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "reason": "Scheduled maintenance window",
                "idempotency_key": "lifecycle-abc123",
            }
        }
    )


class TransferDeviceRequest(BaseModel):
    """Request body for transferring a device between sites."""

    target_site_id: str
    reason: Optional[str] = None
    idempotency_key: Optional[str] = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "target_site_id": "site-456",
                "reason": "Reallocation to store #456",
                "idempotency_key": "transfer-abc123",
            }
        }
    )


class ReEnrolDeviceRequest(BaseModel):
    """Request body for re-enrolling an unpaired device."""

    site_id: str
    device_name: Optional[str] = None
    reason: Optional[str] = None
    idempotency_key: Optional[str] = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "site_id": "site-123",
                "device_name": "Front POS (re-enrolled)",
                "reason": "Hardware refresh complete",
                "idempotency_key": "reenrol-abc123",
            }
        }
    )


# ---------------------------------------------------------------------------
# Suspend
# ---------------------------------------------------------------------------


@router.post("/device/{device_id}/suspend", tags=["Devices"])
async def suspend_device(
    device_id: str,
    payload: LifecycleTransitionRequest,
    request: Request,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Suspend a device: ``active → suspended``.

    Requires operator-level access on the device's site.
    """
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        if not db_user:
            raise HTTPException(status_code=403, detail="User not found")
        db_service = await get_database_service()

        device = await db_service.get_device_by_device_id(
            device_id, include_unpaired=True
        )
        if not device:
            raise HTTPException(status_code=404, detail="Device not found")
        verify_device_belongs_to_user(
            db_user, device, db, minimum_role="manager", unified_fleet_access=True
        )

        # ----- Idempotency check (parity with unpair) -----
        # A retried request (network timeout / double submit) with the same
        # idempotency_key must not re-apply the transition or write a second
        # lifecycle/audit event.
        if payload.idempotency_key:
            async with db_service.get_session() as session:
                existing = await session.execute(
                    select(AuditLog).where(
                        AuditLog.device_id == device.id,
                        AuditLog.event_type == AuditEventType.DEVICE_SUSPENDED.value,
                        AuditLog.event_metadata["idempotency_key"].as_string()
                        == payload.idempotency_key,
                    )
                )
                if existing.scalars().first():
                    logger.info(
                        "Idempotent suspend request for device=%s key=%s",
                        device_id,
                        payload.idempotency_key,
                    )
                    return {
                        "status": "success",
                        "message": f"Device '{device_id}' already suspended",
                        "device_id": device_id,
                        "lifecycle_state": device.lifecycle_state,
                        "connectivity_state": _compute_connectivity(device),
                    }

        current_lifecycle = device.lifecycle_state
        if current_lifecycle != LifecycleState.ACTIVE.value:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Device lifecycle state is '{current_lifecycle}'; "
                    "only 'active' devices may be suspended"
                ),
            )

        device.lifecycle_state = LifecycleState.SUSPENDED.value  # type: ignore[assignment]
        device.is_active = False  # type: ignore[assignment]
        device.status = DeviceStatus.OFFLINE.value  # type: ignore[assignment]

        await db_service.persist_device(device)

        await _record_lifecycle_event(
            db_service,
            device,
            from_state=str(current_lifecycle),
            to_state=LifecycleState.SUSPENDED.value,
            triggered_by_user_id=int(db_user.id),
            reason=payload.reason,
            idempotency_key=payload.idempotency_key,
        )

        ip_address = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")
        audit_logger = get_audit_logger()
        await audit_logger.log_event(
            AuditEventType.DEVICE_SUSPENDED,
            f"Device '{device.name}' ({device.device_id}) suspended by "
            f"{current_user['email']}"
            + (f" — {payload.reason}" if payload.reason else ""),
            device_id=int(device.id),
            site_id=int(device.site_id) if device.site_id else None,
            user_id=int(db_user.id),
            ip_address=ip_address,
            user_agent=user_agent,
            old_values={"lifecycle_state": current_lifecycle},
            new_values={
                "lifecycle_state": LifecycleState.SUSPENDED.value,
                "reason": payload.reason,
            },
            event_metadata={"idempotency_key": payload.idempotency_key},
        )

        await log_error(
            category="lifecycle",
            severity="info",
            error_message=f"Device suspended by {current_user['email']}"
            + (f" — {payload.reason}" if payload.reason else ""),
            device_id=device_id,
            endpoint="/devices/device/{device_id}/suspend",
            context={"action": "suspend", "triggered_by": current_user["email"]},
        )

        logger.info("Device suspended: %s by %s", device_id, current_user["email"])

        return {
            "status": "success",
            "message": f"Device '{device_id}' suspended",
            "device_id": device_id,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to suspend device {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ---------------------------------------------------------------------------
# Resume
# ---------------------------------------------------------------------------


@router.post("/device/{device_id}/resume", tags=["Devices"])
async def resume_device(
    device_id: str,
    payload: LifecycleTransitionRequest,
    request: Request,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Resume/restore a device back to active.

    Works for devices in ``suspended`` state: sets ``lifecycle_state`` back to
    ``active``, ``is_active`` to true and ``status`` to ``online`` so the
    device reappears on the Dashboard and its existing credentials resume
    working immediately.

    Unpaired devices are rejected: unpairing revoked the device credentials,
    so an unpaired record can never authenticate again after a plain resume.
    Those devices must be re-enrolled through the User App flow instead.

    Requires operator-level access on the device's site.
    """
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        if not db_user:
            raise HTTPException(status_code=403, detail="User not found")
        db_service = await get_database_service()

        # Restoring targets devices that are currently hidden (is_active=false),
        # so include unpaired/suspended devices in the lookup.
        device = await db_service.get_device_by_device_id(
            device_id, include_unpaired=True
        )
        if not device:
            raise HTTPException(status_code=404, detail="Device not found")
        verify_device_belongs_to_user(
            db_user, device, db, minimum_role="manager", unified_fleet_access=True
        )

        # ----- Idempotency check (parity with unpair) -----
        if payload.idempotency_key:
            async with db_service.get_session() as session:
                existing = await session.execute(
                    select(AuditLog).where(
                        AuditLog.device_id == device.id,
                        AuditLog.event_type == AuditEventType.DEVICE_RESUMED.value,
                        AuditLog.event_metadata["idempotency_key"].as_string()
                        == payload.idempotency_key,
                    )
                )
                if existing.scalars().first():
                    logger.info(
                        "Idempotent resume request for device=%s key=%s",
                        device_id,
                        payload.idempotency_key,
                    )
                    return {
                        "status": "success",
                        "message": f"Device '{device_id}' already resumed",
                        "device_id": device_id,
                        "lifecycle_state": device.lifecycle_state,
                        "connectivity_state": _compute_connectivity(device),
                    }

        current_lifecycle = device.lifecycle_state
        if current_lifecycle != LifecycleState.SUSPENDED.value:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Device lifecycle state is '{current_lifecycle}'; "
                    "only 'suspended' devices may be resumed. Devices that "
                    "were unpaired must be re-enrolled through the User App "
                    "flow (resume cannot restore their revoked credentials)."
                ),
            )

        device.lifecycle_state = LifecycleState.ACTIVE.value  # type: ignore[assignment]
        device.is_active = True  # type: ignore[assignment]
        device.status = DeviceStatus.ONLINE.value  # type: ignore[assignment]

        await db_service.persist_device(device)

        await _record_lifecycle_event(
            db_service,
            device,
            from_state=str(current_lifecycle),
            to_state=LifecycleState.ACTIVE.value,
            triggered_by_user_id=int(db_user.id),
            reason=payload.reason,
            idempotency_key=payload.idempotency_key,
        )

        ip_address = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")
        audit_logger = get_audit_logger()
        await audit_logger.log_event(
            AuditEventType.DEVICE_RESUMED,
            f"Device '{device.name}' ({device.device_id}) resumed by "
            f"{current_user['email']}"
            + (f" — {payload.reason}" if payload.reason else ""),
            device_id=int(device.id),
            site_id=int(device.site_id) if device.site_id else None,
            user_id=int(db_user.id),
            ip_address=ip_address,
            user_agent=user_agent,
            old_values={"lifecycle_state": current_lifecycle},
            new_values={
                "lifecycle_state": LifecycleState.ACTIVE.value,
                "reason": payload.reason,
            },
            event_metadata={"idempotency_key": payload.idempotency_key},
        )

        await log_error(
            category="lifecycle",
            severity="info",
            error_message=f"Device resumed by {current_user['email']}"
            + (f" — {payload.reason}" if payload.reason else ""),
            device_id=device_id,
            endpoint="/devices/device/{device_id}/resume",
            context={"action": "resume", "triggered_by": current_user["email"]},
        )

        logger.info("Device resumed: %s by %s", device_id, current_user["email"])

        return {
            "status": "success",
            "message": f"Device '{device_id}' resumed",
            "device_id": device_id,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to resume device {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ---------------------------------------------------------------------------
# Retire
# ---------------------------------------------------------------------------


@router.post("/device/{device_id}/retire", tags=["Devices"])
async def retire_device(
    device_id: str,
    payload: LifecycleTransitionRequest,
    request: Request,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Unpair a device on behalf of an operator.

    The ``retired`` state was folded into ``unpaired`` (both revoke credentials
    and hide the device; permanent removal is provided by ``purge``). This is
    the operator-initiated unpair path and the counterpart to the
    device-initiated ``POST /device/{device_id}/unpair``.

    Eligible states: ``pending`` (pre-provisioned but never connected),
    ``active`` and ``suspended``. Retiring an already ``unpaired`` device is an
    idempotent no-op.
    """
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        if not db_user:
            raise HTTPException(status_code=403, detail="User not found")
        db_service = await get_database_service()

        # include_unpaired=True so an already-unpaired device is found and the
        # transition is reported as an idempotent no-op instead of a 404.
        device = await db_service.get_device_by_device_id(
            device_id, include_unpaired=True
        )
        if not device:
            raise HTTPException(status_code=404, detail="Device not found")
        verify_device_belongs_to_user(
            db_user, device, db, minimum_role="manager", unified_fleet_access=True
        )

        current_lifecycle = device.lifecycle_state
        if current_lifecycle == LifecycleState.UNPAIRED.value:
            return {
                "status": "success",
                "message": f"Device '{device_id}' is already unpaired",
                "device_id": device_id,
                "lifecycle_state": LifecycleState.UNPAIRED.value,
            }

        eligible = (
            LifecycleState.PENDING.value,
            LifecycleState.ACTIVE.value,
            LifecycleState.SUSPENDED.value,
        )
        if current_lifecycle not in eligible:
            raise HTTPException(
                status_code=400,
                detail=f"Device lifecycle state is '{current_lifecycle}'; "
                "only 'pending', 'active' or 'suspended' devices may be unpaired",
            )

        await _apply_unpair_transition(
            db_service,
            device,
            reason=payload.reason,
            idempotency_key=payload.idempotency_key,
            triggered_by_user_id=int(db_user.id),
            audit_description=(
                f"Device '{device.name}' ({device.device_id}) unpaired by "
                f"operator {current_user['email']}"
            ),
            audit_event_metadata={
                "idempotency_key": payload.idempotency_key,
                "unpair_endpoint": "POST /device/{device_id}/retire",
            },
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )

        logger.info("Device unpaired: %s by %s", device_id, current_user["email"])

        return {
            "status": "success",
            "message": f"Device '{device_id}' unpaired",
            "device_id": device_id,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to unpair device {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ---------------------------------------------------------------------------
# Re-enrol
# ---------------------------------------------------------------------------


@router.post("/device/{device_id}/reenrol", tags=["Devices"])
async def reenrol_device(
    device_id: str,
    payload: ReEnrolDeviceRequest,
    request: Request,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Re-enrol an unpaired device into a new lifecycle epoch.

    The device must be in ``unpaired`` state.  A new epoch and
    credentials are issued.  Requires operator-level access on
    the target site.
    """
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        if not db_user:
            raise HTTPException(status_code=403, detail="User not found")
        db_service = await get_database_service()

        # Re-enrolment targets unpaired devices, which have is_active=False,
        # so bypass the default active-only filter.
        device = await db_service.get_device_by_device_id(
            device_id, include_unpaired=True
        )
        if not device:
            raise HTTPException(status_code=404, detail="Device not found")

        # Verify access to the target site
        verify_site_access_for_user(
            db_user,
            payload.site_id,
            db,
            minimum_role="manager",
            unified_fleet_access=True,
        )

        current_lifecycle = device.lifecycle_state
        if current_lifecycle != LifecycleState.UNPAIRED.value:
            raise HTTPException(
                status_code=400,
                detail=f"Device lifecycle state is '{current_lifecycle}'; "
                "only 'unpaired' devices may be re-enrolled",
            )

        # Validate target site exists
        site = db.query(Site).filter(Site.site_id == payload.site_id).first()
        if not site:
            raise HTTPException(
                status_code=404, detail=f"Site '{payload.site_id}' not found"
            )

        now = datetime.now(timezone.utc)

        # If the device is being re-enrolled to a different site, close
        # the old assignment and create a new one
        if device.site_id != site.id:
            async with db_service.get_session() as session:
                old_assignment_result = await session.execute(
                    select(DeviceAssignment).where(
                        DeviceAssignment.device_id == device.id,
                        DeviceAssignment.is_current,
                    )
                )
                old_assignment = old_assignment_result.scalars().first()
                if old_assignment:
                    old_assignment.is_current = False  # type: ignore[assignment]
                    old_assignment.unassigned_at = now  # type: ignore[assignment]

                new_assignment = DeviceAssignment(
                    assignment_id=str(uuid.uuid4()),
                    device_id=device.id,
                    site_id=int(site.id),
                    assignment_reason=payload.reason or "re-enrolment",
                    assigned_at=now,
                    is_current=True,
                )
                session.add(new_assignment)

        # Update device
        device.site_id = int(site.id)  # type: ignore[assignment]
        if payload.device_name:
            device.name = payload.device_name  # type: ignore[assignment]
        device.lifecycle_state = LifecycleState.ACTIVE.value  # type: ignore[assignment]
        device.is_active = True  # type: ignore[assignment]

        # Create new lifecycle epoch
        async with db_service.get_session() as session:
            new_epoch = LifecycleEpoch(
                epoch_id=str(uuid.uuid4()),
                device_id=device.id,
                site_id=int(site.id),
                claimed_at=now,
                enrolment_method="re-enrolled",
            )
            session.add(new_epoch)
            await session.flush()
            device.lifecycle_epoch_id = new_epoch.id  # type: ignore[assignment]

        # Issue new credential
        import secrets

        from homepot.app.auth_utils import hash_password

        new_api_key = secrets.token_urlsafe(32)
        new_key_hash = hash_password(new_api_key)
        device.api_key_hash = new_key_hash  # type: ignore[assignment]

        # Persist BEFORE issuing the new credential. persist_device merges the
        # detached Device instance whose "credentials" collection was eagerly
        # loaded with is_active=True; persisting afterwards would cascade the
        # stale collection and re-activate previously-revoked credentials.
        await db_service.persist_device(device)

        # Issue new credential record
        async with db_service.get_session() as session:
            new_credential = DeviceCredential(
                credential_id=str(uuid.uuid4()),
                device_id=device.id,
                key_hash=new_key_hash,
                is_active=True,
                expires_at=datetime.now(timezone.utc) + timedelta(days=365),
            )
            session.add(new_credential)

        await _record_lifecycle_event(
            db_service,
            device,
            from_state=str(current_lifecycle),
            to_state=LifecycleState.ACTIVE.value,
            triggered_by_user_id=int(db_user.id),
            reason=payload.reason or "re-enrolment",
            idempotency_key=payload.idempotency_key,
        )

        ip_address = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")
        audit_logger = get_audit_logger()
        await audit_logger.log_event(
            AuditEventType.DEVICE_RE_ENROLLED,
            f"Device '{device.name}' ({device.device_id}) re-enrolled to site "
            f"'{payload.site_id}' by {current_user['email']}"
            + (f" — {payload.reason}" if payload.reason else ""),
            device_id=int(device.id),
            site_id=int(site.id),
            user_id=int(db_user.id),
            ip_address=ip_address,
            user_agent=user_agent,
            old_values={"lifecycle_state": current_lifecycle},
            new_values={
                "lifecycle_state": LifecycleState.ACTIVE.value,
                "site_id": payload.site_id,
                "reason": payload.reason,
            },
            event_metadata={"idempotency_key": payload.idempotency_key},
        )

        logger.info(
            "Device re-enrolled: %s -> site %s by %s",
            device_id,
            payload.site_id,
            current_user["email"],
        )

        return {
            "status": "success",
            "message": f"Device '{device_id}' re-enrolled to site '{payload.site_id}'",
            "device_id": device_id,
            "api_key": new_api_key,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to re-enrol device {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ---------------------------------------------------------------------------
# Transfer
# ---------------------------------------------------------------------------


@router.post("/device/{device_id}/transfer", tags=["Devices"])
async def transfer_device(
    device_id: str,
    payload: TransferDeviceRequest,
    request: Request,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Transfer a device between sites.

    The caller must have operator+ access on **both** the source and
    target sites.  The current lifecycle epoch is closed, a new epoch
    and assignment are created, credentials are rotated, and a full
    audit trail is produced.
    """
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        if not db_user:
            raise HTTPException(status_code=403, detail="User not found")
        db_service = await get_database_service()

        device = await db_service.get_device_by_device_id(device_id)
        if not device:
            raise HTTPException(status_code=404, detail="Device not found")

        current_lifecycle = device.lifecycle_state
        eligible = (
            LifecycleState.ACTIVE.value,
            LifecycleState.SUSPENDED.value,
        )
        if current_lifecycle not in eligible:
            raise HTTPException(
                status_code=400,
                detail=f"Device lifecycle state is '{current_lifecycle}'; "
                "only 'active' or 'suspended' devices may be transferred",
            )

        # Verify access on source site
        verify_device_belongs_to_user(
            db_user, device, db, minimum_role="manager", unified_fleet_access=True
        )

        # Verify access on target site
        verify_site_access_for_user(
            db_user,
            payload.target_site_id,
            db,
            minimum_role="manager",
            unified_fleet_access=True,
        )

        # Validate target site exists
        target_site = (
            db.query(Site).filter(Site.site_id == payload.target_site_id).first()
        )
        if not target_site:
            raise HTTPException(
                status_code=404,
                detail=f"Target site '{payload.target_site_id}' not found",
            )

        if device.site_id == target_site.id:
            raise HTTPException(
                status_code=400,
                detail="Device is already assigned to the target site",
            )

        now = datetime.now(timezone.utc)

        # Close current assignment
        async with db_service.get_session() as session:
            current_assignment_result = await session.execute(
                select(DeviceAssignment).where(
                    DeviceAssignment.device_id == device.id,
                    DeviceAssignment.is_current,
                )
            )
            current_assignment = current_assignment_result.scalars().first()
            if current_assignment:
                current_assignment.is_current = False  # type: ignore[assignment]
                current_assignment.unassigned_at = now  # type: ignore[assignment]

            # Create new assignment
            new_assignment = DeviceAssignment(
                assignment_id=str(uuid.uuid4()),
                device_id=device.id,
                site_id=int(target_site.id),
                assignment_reason=payload.reason or "transfer",
                assigned_at=now,
                is_current=True,
            )
            session.add(new_assignment)

        # Close current epoch
        if device.lifecycle_epoch_id:
            async with db_service.get_session() as session:
                epoch_result = await session.execute(
                    select(LifecycleEpoch).where(
                        LifecycleEpoch.id == device.lifecycle_epoch_id
                    )
                )
                current_epoch = epoch_result.scalars().first()
                if current_epoch and not current_epoch.ended_at:
                    current_epoch.ended_at = now  # type: ignore[assignment]

        # Update device
        old_site_id = str(device.site_id)
        device.site_id = int(target_site.id)  # type: ignore[assignment]
        device.lifecycle_state = LifecycleState.ACTIVE.value  # type: ignore[assignment]
        device.is_active = True  # type: ignore[assignment]

        # Create new epoch
        async with db_service.get_session() as session:
            new_epoch = LifecycleEpoch(
                epoch_id=str(uuid.uuid4()),
                device_id=device.id,
                site_id=int(target_site.id),
                claimed_at=now,
                enrolment_method="transferred",
            )
            session.add(new_epoch)
            await session.flush()
            device.lifecycle_epoch_id = new_epoch.id  # type: ignore[assignment]

        # Issue new credential
        import secrets

        from homepot.app.auth_utils import hash_password

        new_api_key = secrets.token_urlsafe(32)
        new_key_hash = hash_password(new_api_key)
        device.api_key_hash = new_key_hash  # type: ignore[assignment]

        # Persist BEFORE revoking/issuing credentials. persist_device merges the
        # detached Device instance whose "credentials" collection was eagerly
        # loaded with is_active=True; revoking first and persisting afterwards
        # would cascade the stale collection back and re-activate the revoked
        # credentials (leaving two active credentials).
        await db_service.persist_device(device)

        # Revoke old credentials
        async with db_service.get_session() as session:
            cred_result = await session.execute(
                select(DeviceCredential).where(
                    DeviceCredential.device_id == device.id,
                    DeviceCredential.is_active,
                )
            )
            for cred in cred_result.scalars().all():
                cred.is_active = False  # type: ignore[assignment]
                cred.revoked_at = now  # type: ignore[assignment]

        # Issue new credential record
        async with db_service.get_session() as session:
            new_credential = DeviceCredential(
                credential_id=str(uuid.uuid4()),
                device_id=device.id,
                key_hash=new_key_hash,
                is_active=True,
                expires_at=datetime.now(timezone.utc) + timedelta(days=365),
            )
            session.add(new_credential)

        await _record_lifecycle_event(
            db_service,
            device,
            from_state=str(current_lifecycle),
            to_state=LifecycleState.ACTIVE.value,
            triggered_by_user_id=int(db_user.id),
            reason=payload.reason or "transfer",
            idempotency_key=payload.idempotency_key,
        )

        ip_address = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")
        audit_logger = get_audit_logger()
        await audit_logger.log_event(
            AuditEventType.DEVICE_TRANSFERRED,
            f"Device '{device.name}' ({device.device_id}) transferred from site "
            f"'{old_site_id}' to '{payload.target_site_id}' by "
            f"{current_user['email']}"
            + (f" — {payload.reason}" if payload.reason else ""),
            device_id=int(device.id),
            site_id=int(target_site.id),
            user_id=int(db_user.id),
            ip_address=ip_address,
            user_agent=user_agent,
            old_values={
                "lifecycle_state": current_lifecycle,
                "site_id": old_site_id,
            },
            new_values={
                "lifecycle_state": LifecycleState.ACTIVE.value,
                "site_id": payload.target_site_id,
                "reason": payload.reason,
            },
            event_metadata={"idempotency_key": payload.idempotency_key},
        )

        logger.info(
            "Device transferred: %s -> site %s by %s",
            device_id,
            payload.target_site_id,
            current_user["email"],
        )

        return {
            "status": "success",
            "message": f"Device '{device_id}' transferred to site '{payload.target_site_id}'",
            "device_id": device_id,
            "target_site_id": payload.target_site_id,
            "api_key": new_api_key,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to transfer device {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.put("/device/{device_id}/monitor", tags=["Devices"])
async def toggle_device_monitor(
    device_id: str,
    monitor: bool,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Toggle the monitoring status of a device.

    Adding a device to the Dashboard pins it (``is_monitored=True``) and clears
    any prior dismissal. Removing it clears the flag and records a
    ``monitor_dismissed_until`` cooldown so the anomaly scan does not
    immediately re-pin an auto-monitored device the operator just dismissed.
    """
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        db_service = await get_database_service()

        async with db_service.get_session() as session:
            result = await session.execute(
                select(Device).where(Device.device_id == device_id)
            )
            device = result.scalars().first()

            if not device:
                raise HTTPException(
                    status_code=404, detail=f"Device '{device_id}' not found"
                )

            # Verify access before modifying
            verify_device_belongs_to_user(
                db_user, device, db, minimum_role="manager", unified_fleet_access=True
            )

            device.is_monitored = monitor  # type: ignore
            if monitor:
                device.monitor_dismissed_until = None  # type: ignore
            else:
                dismiss_until = datetime.now(timezone.utc) + timedelta(
                    minutes=MONITOR_DISMISS_MINUTES
                )
                device.monitor_dismissed_until = dismiss_until  # type: ignore
            await session.commit()

            return {
                "message": f"Device monitoring {'enabled' if monitor else 'disabled'}",
                "device_id": device.device_id,
                "is_monitored": device.is_monitored,
                "monitor_dismissed_until": (
                    device.monitor_dismissed_until.isoformat()
                    if device.monitor_dismissed_until
                    else None
                ),
                "monitoring_active": await device_monitoring_active(session, device),
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update device monitor status: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/sites/{site_id}/devices", tags=["Devices"])
async def get_devices_by_site(
    site_id: str,
    include_unpaired: bool = False,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> List[Dict[str, Any]]:
    """Get all devices for a specific site.

    Args:
        site_id: The site's business ID (e.g., 'site-123')
        include_unpaired: Whether to include devices that were unbound/soft-deleted

    Returns:
        List of devices belonging to the site

    Raises:
        HTTPException: 404 if site not found, 403 if no access
    """
    try:
        # Verify user can access this site
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        verify_site_access_for_user(db_user, site_id, db, unified_fleet_access=True)

        db_service = await get_database_service()

        # Verify site exists
        site = await db_service.get_site_by_site_id(site_id)
        if not site:
            raise HTTPException(status_code=404, detail=f"Site '{site_id}' not found")

        # Get devices for this site
        devices = await db_service.get_devices_by_site_id(
            site_id, include_unpaired=include_unpaired
        )

        # Basic alert counting (can be optimized with a single query if needed)
        alert_map = {}
        if devices:
            device_ids = [d.device_id for d in devices]
            async with db_service.get_session() as session:
                alerts_query = (
                    select(
                        analytics_models.Alert.device_id,
                        func.count(analytics_models.Alert.id),
                    )
                    .where(
                        analytics_models.Alert.device_id.in_(device_ids),
                        analytics_models.Alert.status == "active",
                    )
                    .group_by(analytics_models.Alert.device_id)
                )
                result = await session.execute(alerts_query)
                for row in result:
                    # row is (device_id, count)
                    alert_map[row[0]] = row[1]

        return [
            {
                "site_id": site.site_id,
                "device_id": d.device_id,
                "name": d.name,
                "device_type": d.device_type,
                "os_details": d.os_details,
                "os_family": os_family(
                    d.config.get("os")
                    if d.config and isinstance(d.config, dict)
                    else None
                )
                or os_family(cast(Optional[str], d.os_details)),
                "device_role": _device_role_view(d),
                "management_mode": _device_management_mode_view(d),
                "lifecycle_state": d.lifecycle_state,
                "is_active": d.is_active,
                "connectivity_state": _compute_connectivity(d),
                "health_state": d.health_state or HealthState.UNKNOWN.value,
                "pairing_status": (
                    "unpaired"
                    if d.lifecycle_state == LifecycleState.UNPAIRED.value
                    else "paired"
                ),
                "status": d.status,
                "ip_address": d.ip_address,
                "is_monitored": d.is_monitored,
                "monitor_dismissed_until": (
                    d.monitor_dismissed_until.isoformat()
                    if d.monitor_dismissed_until
                    else None
                ),
                "is_simulated": d.is_simulated,
                "active_alerts": alert_map.get(d.device_id, 0),
                "enrollment_method": getattr(d, "enrollment_method", "pre-provisioned"),
                "device_source": d.config.get("device_source") if d.config else None,
                "agent_version": d.config.get("agent_version") if d.config else None,
                "last_seen": d.last_seen.isoformat() if d.last_seen else None,
                "last_heartbeat_at": (
                    d.last_heartbeat_at.isoformat() if d.last_heartbeat_at else None
                ),
                "credential_status": (
                    "active"
                    if any(c.is_active for c in (d.credentials or []))
                    else "inactive"
                ),
                "created_at": d.created_at.isoformat() if d.created_at else None,
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            }
            for d in devices
        ]

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get devices for site {site_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to get devices. Please check server logs."
        )


@router.get("/device/{device_id}/metrics", tags=["Devices"])
async def get_device_metrics(
    device_id: str,
    limit: int = 100,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> List[Dict[str, Any]]:
    """Get performance metrics for a specific device."""
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        db_service = await get_database_service()
        async with db_service.get_session() as session:
            # First find the device PK
            result = await session.execute(
                select(Device).where(Device.device_id == device_id)
            )
            device = result.scalars().first()
            if not device:
                raise HTTPException(status_code=404, detail="Device not found")
            verify_device_belongs_to_user(
                db_user, device, db, unified_fleet_access=True
            )

            # Fetch metrics
            metrics_result = await session.execute(
                select(analytics_models.DeviceMetrics)
                .where(analytics_models.DeviceMetrics.device_id == device.id)
                .order_by(desc(analytics_models.DeviceMetrics.timestamp))
                .limit(limit)
            )
            metrics = metrics_result.scalars().all()

            return [
                {
                    "timestamp": m.timestamp.isoformat(),
                    "cpu_percent": m.cpu_percent,
                    "memory_percent": m.memory_percent,
                    "disk_percent": m.disk_percent,
                    "network_latency_ms": m.network_latency_ms,
                    "transaction_count": m.transaction_count,
                    "error_rate": m.error_rate,
                    "extra_metrics": m.extra_metrics,
                }
                for m in metrics
            ]
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get metrics for {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/device/{device_id}/audit-logs", tags=["Devices"])
async def get_device_audit_logs(
    device_id: str,
    limit: int = 50,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> List[Dict[str, Any]]:
    """Get audit logs for a specific device."""
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        db_service = await get_database_service()
        async with db_service.get_session() as session:
            # Find device PK
            result = await session.execute(
                select(Device).where(Device.device_id == device_id)
            )
            device = result.scalars().first()
            if not device:
                raise HTTPException(status_code=404, detail="Device not found")
            verify_device_belongs_to_user(
                db_user, device, db, unified_fleet_access=True
            )

            # Fetch logs
            logs_result = await session.execute(
                select(AuditLog)
                .where(AuditLog.device_id == device.id)
                .order_by(desc(AuditLog.created_at))
                .limit(limit)
            )
            logs = logs_result.scalars().all()

            return [
                {
                    "id": log.id,
                    "event_type": log.event_type,
                    "description": log.description,
                    "created_at": log.created_at.isoformat(),
                    "user_id": log.user_id,
                    "ip_address": log.ip_address,
                }
                for log in logs
            ]
    except HTTPException:
        raise


@router.get("/device/{device_id}/jobs", tags=["Devices"])
async def get_device_jobs(
    device_id: str,
    limit: int = 50,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> List[Dict[str, Any]]:
    """Get job history for a specific device."""
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        db_service = await get_database_service()
        async with db_service.get_session() as session:
            result = await session.execute(
                select(Device).where(Device.device_id == device_id)
            )
            device = result.scalars().first()
            if not device:
                raise HTTPException(status_code=404, detail="Device not found")
            verify_device_belongs_to_user(
                db_user, device, db, unified_fleet_access=True
            )

            jobs_result = await session.execute(
                select(Job)
                .where(Job.device_id == device.id)
                .order_by(desc(Job.created_at))
                .limit(limit)
            )
            jobs = jobs_result.scalars().all()

            return [
                {
                    "job_id": j.job_id,
                    "action": j.action,
                    "status": j.status,
                    "priority": j.priority,
                    "created_at": j.created_at.isoformat(),
                    "completed_at": (
                        j.completed_at.isoformat() if j.completed_at else None
                    ),
                    "result": j.result,
                }
                for j in jobs
            ]
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get jobs for {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/device/{device_id}/error-logs", tags=["Devices"])
async def get_device_error_logs(
    device_id: str,
    limit: int = 50,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> List[Dict[str, Any]]:
    """Get error logs for a specific device."""
    try:
        from sqlalchemy import String as SA_String
        from sqlalchemy import cast as sa_cast

        db_user_opt = cast(
            "User", db.query(User).filter(User.email == current_user["email"]).first()
        )
        if not db_user_opt:
            raise HTTPException(status_code=403, detail="User not found")
        db_user: User = db_user_opt  # type: ignore[assignment]
        db_service = await get_database_service()
        async with db_service.get_session() as session:
            dev_result = await session.execute(
                select(Device).where(Device.device_id == device_id)
            )
            dev = dev_result.scalars().first()
            if dev:
                verify_device_belongs_to_user(
                    db_user, dev, db, unified_fleet_access=True
                )

            # Query using the context JSON column since device_id column was removed.
            # Security-posture lines now live in device_posture_events, so they
            # are excluded here to keep Live Logs operational only.
            errors_result = await session.execute(
                select(analytics_models.ErrorLog)
                .where(
                    analytics_models.ErrorLog.category != "security",
                    sa_cast(
                        analytics_models.ErrorLog.context["original_device_id"],
                        SA_String,
                    )
                    == f'"{device_id}"',
                )
                .order_by(desc(analytics_models.ErrorLog.timestamp))
                .limit(limit)
            )
            # Fallback: check unquoted match if the cast result doesn't include quotes
            errors = errors_result.scalars().all()
            if not errors:
                errors_result = await session.execute(
                    select(analytics_models.ErrorLog)
                    .where(
                        analytics_models.ErrorLog.category != "security",
                        sa_cast(
                            analytics_models.ErrorLog.context["original_device_id"],
                            SA_String,
                        )
                        == device_id,
                    )
                    .order_by(desc(analytics_models.ErrorLog.timestamp))
                    .limit(limit)
                )
                errors = errors_result.scalars().all()

            return [
                {
                    "timestamp": e.timestamp.isoformat(),
                    "category": e.category,
                    "severity": e.severity,
                    "error_code": e.error_code,
                    "error_message": e.error_message,
                    "resolved": e.resolved,
                    "context": e.context,
                }
                for e in errors
            ]
    except Exception as e:
        logger.error(f"Failed to get error logs for {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/device/{device_id}/posture-events", tags=["Devices"])
async def get_device_posture_events(
    device_id: str,
    limit: int = 50,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> List[Dict[str, Any]]:
    """Get the security-posture snapshot history for a device."""
    try:
        db_user_opt = cast(
            "User", db.query(User).filter(User.email == current_user["email"]).first()
        )
        if not db_user_opt:
            raise HTTPException(status_code=403, detail="User not found")
        db_user: User = db_user_opt  # type: ignore[assignment]
        db_service = await get_database_service()
        async with db_service.get_session() as session:
            dev_result = await session.execute(
                select(Device).where(Device.device_id == device_id)
            )
            dev = dev_result.scalars().first()
            if not dev:
                raise HTTPException(status_code=404, detail="Device not found")
            verify_device_belongs_to_user(db_user, dev, db, unified_fleet_access=True)

            events_result = await session.execute(
                select(analytics_models.DevicePostureEvent)
                .where(analytics_models.DevicePostureEvent.device_id == dev.id)
                .order_by(desc(analytics_models.DevicePostureEvent.timestamp))
                .limit(limit)
            )
            events = events_result.scalars().all()

            return [
                {
                    "timestamp": e.timestamp.isoformat(),
                    "level": e.level,
                    "summary": e.summary,
                    "av_status": e.av_status,
                    "firewall_status": e.firewall_status,
                    "active_threat_count": e.active_threat_count,
                    "av_definitions_age_days": e.av_definitions_age_days,
                    "disk_encryption_status": e.disk_encryption_status,
                    "secure_boot_status": e.secure_boot_status,
                    "pending_reboot": e.pending_reboot,
                    "os_security_update_age_days": e.os_security_update_age_days,
                    "network_quality_status": e.network_quality_status,
                }
                for e in events
            ]
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Failed to get posture events for {device_id}: {e}", exc_info=True
        )
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/device/{device_id}/push-logs", tags=["Devices"])
async def get_device_push_logs(device_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    """Get push notification delivery logs for a specific device."""
    try:
        from sqlalchemy import select

        from homepot.app.models.AnalyticsModel import PushNotificationLog

        db_service = await get_database_service()
        async with db_service.get_session() as session:
            logs_result = await session.execute(
                select(PushNotificationLog)
                .where(PushNotificationLog.device_id == device_id)
                .order_by(PushNotificationLog.sent_at.desc())
                .limit(limit)
            )
            logs = logs_result.scalars().all()

        return [
            {
                "message_id": log.message_id,
                "provider": log.provider,
                "status": log.status,
                "title": payload.get("title", ""),
                "body": payload.get("body", ""),
                "sent_at": log.sent_at.isoformat() if log.sent_at else None,
                "received_at": (
                    log.received_at.isoformat() if log.received_at else None
                ),
                "latency_ms": log.latency_ms,
                "error_message": log.error_message,
            }
            for log in logs
            for payload in [
                (
                    log.payload
                    if isinstance(log.payload, dict)
                    else ({} if log.payload is None else {"data": log.payload})
                )
            ]
        ]
    except Exception as e:
        logger.error(f"Failed to get push logs for {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/device/{device_id}/alerts", tags=["Devices"])
async def get_device_alerts(
    device_id: str,
    limit: int = 5,
    db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> List[Dict[str, Any]]:
    """Get active and recent alerts for a specific device."""
    try:
        db_user = cast(
            User, db.query(User).filter(User.email == current_user["email"]).first()
        )
        db_service = await get_database_service()
        async with db_service.get_session() as session:
            dev_result = await session.execute(
                select(Device).where(Device.device_id == device_id)
            )
            dev = dev_result.scalars().first()
            if not dev:
                raise HTTPException(status_code=404, detail="Device not found")
            verify_device_belongs_to_user(db_user, dev, db, unified_fleet_access=True)

            alerts_result = await session.execute(
                select(analytics_models.Alert)
                .where(analytics_models.Alert.device_id == device_id)
                .order_by(
                    desc(analytics_models.Alert.status == "active"),
                    desc(analytics_models.Alert.timestamp),
                )
                .limit(limit)
            )
            alerts = alerts_result.scalars().all()

            return [
                {
                    "id": a.id,
                    "title": a.title,
                    "description": a.description,
                    "severity": a.severity,
                    "category": a.category,
                    "status": a.status,
                    "ai_confidence": a.ai_confidence,
                    "ai_recommendation": a.ai_recommendation,
                    "timestamp": a.timestamp.isoformat() if a.timestamp else None,
                    "resolved_at": (
                        a.resolved_at.isoformat() if a.resolved_at else None
                    ),
                    "resolved_by": a.resolved_by,
                }
                for a in alerts
            ]
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get alerts for {device_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")
