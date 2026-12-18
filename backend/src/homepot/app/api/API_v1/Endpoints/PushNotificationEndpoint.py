"""API endpoints for managing push notifications in the HomePot system."""

# mypy: ignore-errors
# Note: Type checking disabled for this file due to dynamic audit logging API
# TODO: Update audit logging calls to match current AuditLogger signature

from datetime import datetime, timezone
import logging
from typing import Any, Dict, List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from homepot.app.auth_utils import get_current_device
from homepot.app.models.AnalyticsModel import PushNotificationLog
from homepot.audit import AuditEventType, get_audit_logger
from homepot.database import get_database_service
from homepot.models import Device
from homepot.push_notifications.factory import PushNotificationProvider

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

router = APIRouter()
audit_logger = get_audit_logger()


# Pydantic models for API requests/responses
class PushSubscription(BaseModel):
    """Model for push notification subscription."""

    platform: str = Field(
        ..., description="Platform type (fcm, wns, apns, web_push, mqtt)"
    )
    device_token: str = Field(
        ..., description="Device token or subscription info (JSON for Web Push)"
    )
    device_info: Optional[Dict[str, Any]] = Field(
        default=None, description="Additional device information"
    )
    user_id: Optional[str] = Field(
        default=None, description="User ID associated with subscription"
    )
    device_id: Optional[str] = Field(default=None, description="Device ID for tracking")


class SendNotificationRequest(BaseModel):
    """Request model for sending push notification."""

    platform: str = Field(
        ..., description="Platform type (fcm, wns, apns, web_push, mqtt)"
    )
    device_token: str = Field(..., description="Device token or subscription info")
    title: str = Field(..., description="Notification title", max_length=200)
    body: str = Field(..., description="Notification body", max_length=500)
    data: Optional[Dict[str, Any]] = Field(
        default=None, description="Additional notification data"
    )
    priority: Optional[str] = Field(
        default="normal", description="Notification priority (high, normal, low)"
    )
    badge: Optional[int] = Field(default=None, description="Badge count (APNs)")
    sound: Optional[str] = Field(default=None, description="Sound file name")
    icon: Optional[str] = Field(default=None, description="Notification icon URL")
    image: Optional[str] = Field(default=None, description="Image URL")
    ttl: Optional[int] = Field(default=86400, description="Time to live in seconds")


class BulkNotificationRequest(BaseModel):
    """Request model for sending bulk notifications."""

    platform: str = Field(..., description="Platform type")
    device_tokens: List[str] = Field(
        ..., description="List of device tokens", min_length=1, max_length=1000
    )
    title: str = Field(..., description="Notification title", max_length=200)
    body: str = Field(..., description="Notification body", max_length=500)
    data: Optional[Dict[str, Any]] = Field(
        default=None, description="Additional notification data"
    )


class TopicNotificationRequest(BaseModel):
    """Request model for MQTT topic-based notifications."""

    topic: str = Field(..., description="MQTT topic to publish to")
    message: str = Field(..., description="Message payload")
    qos: Optional[int] = Field(default=1, description="Quality of Service (0, 1, 2)")
    retain: Optional[bool] = Field(default=False, description="Retain message flag")


class PushAckRequest(BaseModel):
    """Request model for push notification acknowledgment."""

    message_id: str = Field(..., description="Unique message ID from the push payload")
    device_id: str = Field(..., description="Device ID acknowledging receipt")
    received_at: Optional[str] = Field(
        None, description="ISO timestamp when device received message"
    )
    status: str = Field(default="delivered", description="Status (delivered, failed)")
    error_message: Optional[str] = Field(None, description="Error details if failed")


# Get push notification provider instance
async def get_push_provider(platform: str):
    """Get push notification provider for the specified platform."""
    try:
        provider = PushNotificationProvider.create_provider(platform)
        await provider.initialize()
        return provider
    except ValueError as e:
        logger.error(f"Invalid platform '{platform}': {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Invalid platform '{platform}'. "
                "Supported: fcm, wns, apns, web_push, mqtt"
            ),
        )
    except Exception as e:
        logger.error(
            f"Failed to initialize provider for '{platform}': {e}", exc_info=True
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                f"Failed to initialize {platform} provider. "
                "Please check server logs."
            ),
        )


@router.get("/vapid-public-key", tags=["Push Notifications"])
async def get_vapid_public_key() -> Dict[str, str]:
    """Get VAPID public key for Web Push subscriptions."""
    try:
        provider = await get_push_provider("web_push")
        public_key = provider.get_vapid_public_key()

        audit_logger.log_event(
            event_type=AuditEventType.API_CALL,
            message="Retrieved VAPID public key",
            metadata={"platform": "web_push"},
        )

        return {
            "publicKey": public_key,
            "platform": "web_push",
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }
    except Exception as e:
        logger.error(f"Failed to get VAPID public key: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get VAPID public key. Please check server logs.",
        )


@router.post(
    "/subscribe", status_code=status.HTTP_201_CREATED, tags=["Push Notifications"]
)
async def subscribe_to_push(subscription: PushSubscription) -> Dict[str, Any]:
    """
    Register a device for push notifications.

    Validates the device token and stores subscription information.
    """
    try:
        provider = await get_push_provider(subscription.platform)

        # Validate device token
        is_valid = await provider.validate_device_token(subscription.device_token)

        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid device token for platform '{subscription.platform}'",
            )

        audit_logger.log_event(
            event_type=AuditEventType.DEVICE_REGISTERED,
            message=f"Device subscribed to {subscription.platform} push notifications",
            metadata={
                "platform": subscription.platform,
                "device_id": subscription.device_id,
                "user_id": subscription.user_id,
            },
        )

        return {
            "success": True,
            "message": "Successfully subscribed to push notifications",
            "platform": subscription.platform,
            "device_id": subscription.device_id,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Subscription failed for {subscription.platform}: {e}", exc_info=True
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Subscription failed. Please check server logs.",
        )


@router.post("/send", tags=["Push Notifications"])
async def send_notification(request: SendNotificationRequest) -> Dict[str, Any]:
    """
    Send a push notification to a specific device.

    Supports all platforms: FCM, WNS, APNs, Web Push, and MQTT.
    """
    try:
        provider = await get_push_provider(request.platform)

        # Generate unique message ID for tracking
        message_id = str(uuid.uuid4())

        # Build notification payload
        notification_data = {
            "title": request.title,
            "body": request.body,
            "data": request.data or {},
        }
        # Inject message_id into data for client ACK
        notification_data["data"]["message_id"] = message_id

        # Add optional fields if provided
        if request.priority:
            notification_data["priority"] = request.priority
        if request.badge is not None:
            notification_data["badge"] = request.badge
        if request.sound:
            notification_data["sound"] = request.sound
        if request.icon:
            notification_data["icon"] = request.icon
        if request.image:
            notification_data["image"] = request.image
        if request.ttl:
            notification_data["ttl"] = request.ttl

        # Send notification
        result = await provider.send_notification(
            device_token=request.device_token, notification_data=notification_data
        )

        success = result.get("success", False)

        # Persist log to DB
        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:
                log_entry = PushNotificationLog(
                    message_id=message_id,
                    provider=request.platform,
                    sent_at=datetime.now(timezone.utc).replace(tzinfo=None),
                    status="sent" if success else "failed",
                    error_message=result.get("message") if not success else None,
                    # We don't have device_id or job_id in the simple request model yet,
                    # but we can improve this later if needed.
                )
                session.add(log_entry)
                await session.commit()
        except Exception as db_err:
            logger.error(f"Failed to save push log: {db_err}")

        audit_logger.log_event(
            event_type=AuditEventType.NOTIFICATION_SENT,
            message=f"Push notification sent via {request.platform}",
            metadata={
                "platform": request.platform,
                "message_id": message_id,
                "title": request.title,
                "success": result.get("success", False),
            },
        )

        return {
            "success": result.get("success", False),
            "message": result.get("message", "Notification sent"),
            "platform": request.platform,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "details": result,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to send notification via {request.platform}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send notification: {str(e)}",
        )


@router.post("/send-bulk", tags=["Push Notifications"])
async def send_bulk_notifications(request: BulkNotificationRequest) -> Dict[str, Any]:
    """
    Send push notifications to multiple devices.

    Efficiently sends the same notification to multiple device tokens.
    """
    try:
        provider = await get_push_provider(request.platform)

        # Build notification payload
        notification_data = {
            "title": request.title,
            "body": request.body,
            "data": request.data or {},
        }

        # Send bulk notification
        result = await provider.send_bulk_notifications(
            device_tokens=request.device_tokens, notification_data=notification_data
        )

        audit_logger.log_event(
            event_type=AuditEventType.NOTIFICATION_SENT,
            message=f"Bulk push notifications sent via {request.platform}",
            metadata={
                "platform": request.platform,
                "device_count": len(request.device_tokens),
                "success_count": result.get("success_count", 0),
                "failure_count": result.get("failure_count", 0),
            },
        )

        return {
            "success": True,
            "message": "Bulk notifications processed",
            "platform": request.platform,
            "total": len(request.device_tokens),
            "success_count": result.get("success_count", 0),
            "failure_count": result.get("failure_count", 0),
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "details": result,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to send bulk notifications via {request.platform}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send bulk notifications: {str(e)}",
        )


@router.post("/mqtt/publish", tags=["Push Notifications", "MQTT"])
async def publish_mqtt_topic(request: TopicNotificationRequest) -> Dict[str, Any]:
    """
    Publish a message to an MQTT topic.

    Specifically for MQTT-based push notifications to IoT/Industrial devices.
    """
    try:
        provider = await get_push_provider("mqtt")

        # Send topic notification
        result = await provider.send_topic_notification(
            topic=request.topic,
            message=request.message,
            qos=request.qos,
            retain=request.retain,
        )

        audit_logger.log_event(
            event_type=AuditEventType.NOTIFICATION_SENT,
            message=f"MQTT message published to topic: {request.topic}",
            metadata={
                "platform": "mqtt",
                "topic": request.topic,
                "qos": request.qos,
                "retain": request.retain,
            },
        )

        return {
            "success": result.get("success", False),
            "message": "MQTT message published",
            "topic": request.topic,
            "qos": request.qos,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to publish MQTT message: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to publish MQTT message: {str(e)}",
        )


@router.get("/platforms", tags=["Push Notifications"])
async def list_platforms() -> Dict[str, Any]:
    """List all available push notification platforms and their status."""
    platforms_info = []

    for platform in ["fcm", "wns", "apns", "web_push", "mqtt"]:
        try:
            provider = await get_push_provider(platform)
            info = await provider.get_platform_info()
            platforms_info.append(
                {"platform": platform, "available": True, "info": info}
            )
        except Exception as e:
            logger.warning(f"Platform {platform} unavailable: {e}")
            platforms_info.append(
                {
                    "platform": platform,
                    "available": False,
                    "error": "Platform unavailable",
                }
            )

    return {
        "platforms": platforms_info,
        "total": len(platforms_info),
        "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }


@router.get("/platforms/{platform}/info", tags=["Push Notifications"])
async def get_platform_info(platform: str) -> Dict[str, Any]:
    """Get detailed information about a specific platform."""
    try:
        provider = await get_push_provider(platform)
        info = await provider.get_platform_info()

        return {
            "platform": platform,
            "info": info,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get platform info for {platform}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get platform info: {str(e)}",
        )


@router.post("/test", tags=["Push Notifications"])
async def send_test_notification(platform: str, device_token: str) -> Dict[str, Any]:
    """
    Send a test notification to verify the setup.

    Useful for testing push notification configuration.
    """
    try:
        provider = await get_push_provider(platform)

        test_notification = {
            "title": "HOMEPOT Test Notification",
            "body": f"This is a test notification from HOMEPOT on {platform}",
            "data": {
                "test": True,
                "timestamp": datetime.now(timezone.utc)
                .replace(tzinfo=None)
                .isoformat(),
                "platform": platform,
            },
        }

        result = await provider.send_notification(
            device_token=device_token, notification_data=test_notification
        )

        audit_logger.log_event(
            event_type=AuditEventType.NOTIFICATION_SENT,
            message=f"Test notification sent via {platform}",
            metadata={"platform": platform, "test": True},
        )

        return {
            "success": result.get("success", False),
            "message": "Test notification sent",
            "platform": platform,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "details": result,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to send test notification via {platform}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send test notification: {str(e)}",
        )


@router.post("/ack", tags=["Push Notifications"])
async def acknowledge_push_notification(ack_request: PushAckRequest) -> Dict[str, str]:
    """
    Acknowledge receipt of a push notification from a device.

    This endpoint is called by the client SDK immediately upon receiving a push.
    It updates the PushNotificationLog with the delivery timestamp and calculates
    latency.
    """
    try:
        db_service = await get_database_service()
        async with db_service.get_session() as session:
            from sqlalchemy import select

            # Find the log entry
            result = await session.execute(
                select(PushNotificationLog).where(
                    PushNotificationLog.message_id == ack_request.message_id
                )
            )
            log_entry = result.scalar_one_or_none()

            if log_entry:
                # Update delivery status. The database stores naive UTC
                # timestamps, while clients may send an ISO timestamp with an
                # offset (e.g. ``+00:00`` or ``Z``). Normalise both sides to
                # naive UTC before subtracting so latency calculation does not
                # raise a naive/aware comparison error.
                log_entry.status = ack_request.status
                if ack_request.received_at:
                    received_at = datetime.fromisoformat(
                        ack_request.received_at.replace("Z", "+00:00")
                    )
                    if received_at.tzinfo is not None:
                        received_at = received_at.astimezone(timezone.utc).replace(
                            tzinfo=None
                        )
                else:
                    received_at = datetime.now(timezone.utc).replace(tzinfo=None)
                log_entry.received_at = received_at

                # Calculate latency
                sent_at = log_entry.sent_at
                if isinstance(sent_at, datetime) and sent_at.tzinfo is not None:
                    sent_at = sent_at.astimezone(timezone.utc).replace(tzinfo=None)
                if sent_at and received_at:
                    latency = (received_at - sent_at).total_seconds() * 1000
                    log_entry.latency_ms = max(0, int(latency))

                if ack_request.error_message:
                    log_entry.error_message = ack_request.error_message

                session.add(log_entry)
                await session.commit()

                logger.info(
                    f"Push Ack: {ack_request.message_id} "
                    f"delivered in {log_entry.latency_ms}ms"
                )
            else:
                logger.warning(
                    f"Push Ack received for unknown message_id: "
                    f"{ack_request.message_id}"
                )

        return {"status": "acknowledged"}

    except Exception as e:
        logger.error(f"Failed to process push ack: {e}", exc_info=True)
        # Do not fail the request, just log error
        return {
            "status": "error",
            "message": "An internal error occurred processing the acknowledgment",
        }


@router.get("/pending", tags=["Push Notifications"])
async def get_pending_pushes(
    current_device: Device = Depends(get_current_device),
) -> Dict[str, Any]:
    """Get undelivered push notifications for the authenticated device.

    The device polls this endpoint and acknowledges each push once it has
    been received/displayed, advancing the delivery lifecycle (sent -> delivered).
    """
    try:
        from sqlalchemy import select

        db_service = await get_database_service()
        async with db_service.get_session() as session:
            result = await session.execute(
                select(PushNotificationLog)
                .where(
                    PushNotificationLog.device_id == current_device.device_id,
                    PushNotificationLog.status == "sent",
                )
                .order_by(PushNotificationLog.sent_at.asc())
                .limit(50)
            )
            pushes = result.scalars().all()

        return {
            "device_id": current_device.device_id,
            "pushes": [
                {
                    "message_id": p.message_id,
                    "provider": p.provider,
                    "payload": p.payload,
                    "sent_at": p.sent_at.isoformat() if p.sent_at else None,
                    "status": p.status,
                }
                for p in pushes
            ],
        }
    except Exception as e:
        logger.error(f"Failed to fetch pending pushes: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch pending pushes",
        )
