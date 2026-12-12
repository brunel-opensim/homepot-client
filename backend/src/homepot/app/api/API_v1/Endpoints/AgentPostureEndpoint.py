"""API endpoint for device security-posture reporting.

Devices post a posture snapshot here every security check. The endpoint stores
one ``device_posture_events`` row per report, promoting the
compliance-critical signals out of the ``context`` dictionary into scalar
columns so the Dashboard's Posture tab and the backend's filtering/alerting
can query them without parsing JSON.

This replaces the old behaviour of posting the security check as a
``security``-category Live Logs line (see ``homepot.agent.utils.event_reporter``).
"""

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from homepot.app.auth_utils import get_current_device
from homepot.app.models.AnalyticsModel import DevicePostureEvent
from homepot.app.schemas.agent import AgentPostureRequest
from homepot.database import get_database_service
from homepot.models import Device

logger = logging.getLogger(__name__)
router = APIRouter()

_STR_FIELDS = (
    "av_status",
    "firewall_status",
    "disk_encryption_status",
    "secure_boot_status",
    "pending_reboot",
    "network_quality_status",
)
_INT_FIELDS = (
    "active_threat_count",
    "av_definitions_age_days",
    "os_security_update_age_days",
)


def _scalars(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Extract the scalar posture columns from the report context."""
    values: Dict[str, Any] = {}
    if not isinstance(context, dict):
        return values
    for key in _STR_FIELDS:
        value = context.get(key)
        if isinstance(value, str):
            values[key] = value
    for key in _INT_FIELDS:
        value = context.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            values[key] = value
    return values


@router.post("/posture", tags=["Agent"])
async def report_posture(
    payload: AgentPostureRequest,
    current_device: Device = Depends(get_current_device),
) -> Dict[str, Any]:
    """Store a device security-posture snapshot."""
    if current_device.device_id != payload.device_id:
        raise HTTPException(
            status_code=403,
            detail="Authenticated device does not match payload device_id",
        )
    try:
        scalars = _scalars(payload.context)
        db_service = await get_database_service()
        async with db_service.get_session() as session:
            # Resolve the device PK in the same session as the insert so the
            # FK is always valid and the row is attributed to a real device.
            device_pk = await session.scalar(
                select(Device.id).where(Device.device_id == payload.device_id)
            )
            if device_pk is None:
                raise HTTPException(404, detail="Device not found")
            event = DevicePostureEvent(
                device_id=int(device_pk),
                level=payload.level or "info",
                summary=payload.message,
                context=payload.context,
                **scalars,
            )
            session.add(event)
            await session.commit()
        return {"status": "success", "message": "Posture stored"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to store posture: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
