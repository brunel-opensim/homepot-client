"""API endpoints for analytics data collection and querying."""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from homepot.app.auth_utils import TokenData, get_current_device, get_current_user
from homepot.app.models import AnalyticsModel as models
from homepot.app.utils.smart_filter import SmartDataFilter
from homepot.database import get_db
from homepot.models import Device, derive_provenance

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

router = APIRouter()

# Initialize Smart Filter
# In a real production app with multiple workers, this should be a Redis-backed service
smart_filter = SmartDataFilter(snapshot_interval=300, change_threshold=0.05)


# ==================== Data Collection Endpoints ====================


@router.post("/analytics/user-activity", status_code=status.HTTP_201_CREATED)
async def log_user_activity(
    activity: Dict[str, Any],
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Log user activity from frontend.

    Expected payload:
    {
        "activity_type": "page_view|click|search|interaction",
        "page_url": "/dashboard",
        "element_id": "button_export",
        "search_query": "device status",
        "metadata": {...},
        "duration_ms": 1500
    }
    """
    try:
        activity_log = models.UserActivity(
            user_id=current_user.email,
            session_id=activity.get("session_id"),
            activity_type=activity.get("activity_type"),
            page_url=activity.get("page_url"),
            element_id=activity.get("element_id"),
            search_query=activity.get("search_query"),
            extra_data=activity.get("extra_data") or activity.get("metadata"),
            duration_ms=activity.get("duration_ms"),
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(activity_log)
        db.commit()

        return {"success": True, "message": "Activity logged"}

    except Exception as e:
        logger.error(f"Error logging user activity: {str(e)}")
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to log activity")


@router.post("/analytics/error", status_code=status.HTTP_201_CREATED)
async def log_error(
    error: Dict[str, Any],
    db: Session = Depends(get_db),
    current_user: Optional[TokenData] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Log application errors.

    Expected payload:
    {
        "category": "api|database|external_service|validation",
        "severity": "critical|error|warning|info",
        "error_code": "AUTH_001",
        "error_message": "Authentication failed",
        "stack_trace": "...",
        "endpoint": "/api/v1/auth/login",
        "user_id": "user@example.com",
        "device_id": "device-123",
        "context": {...}
    }
    """
    try:
        # Smart Filtering (Deduplication)
        device_id = error.get("device_id")
        error_code = error.get("error_code", "unknown")
        error_message = error.get("error_message", "unknown")

        # Only filter if we have a device_id (system errors might not have one)
        if device_id and not smart_filter.should_store_error(
            device_id, str(error_code), str(error_message)
        ):
            return {
                "success": True,
                "message": "Error filtered (duplicate)",
            }

        # Prepare context data
        context_data = error.get("context") or {}
        if not isinstance(context_data, dict):
            context_data = {"original_context": context_data}
        if device_id:
            context_data["device_id"] = device_id

        # Resolve provenance from the device when one is supplied so the
        # error row carries an immutable provenance snapshot.
        provenance = None
        if device_id:
            from sqlalchemy import select

            result = db.execute(select(Device).where(Device.device_id == device_id))
            device = result.scalar_one_or_none()
            if device:
                derived = derive_provenance(device)
                provenance = derived.value if derived else None

        error_log = models.ErrorLog(
            category=error.get("category", "unknown"),
            severity=error.get("severity", "error"),
            error_code=error.get("error_code"),
            error_message=error.get("error_message", "Unknown error"),
            stack_trace=error.get("stack_trace"),
            endpoint=error.get("endpoint"),
            user_id=error.get("user_id"),
            # device_id removed from model
            context=context_data,
            provenance=provenance,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(error_log)
        db.commit()

        return {"success": True, "message": "Error logged"}

    except Exception as e:
        logger.error(f"Error logging error: {str(e)}")
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to log error")


@router.post("/analytics/device-metrics", status_code=status.HTTP_201_CREATED)
async def log_device_metrics(
    metrics: Dict[str, Any],
    db: Session = Depends(get_db),
    device: Device = Depends(get_current_device),
) -> Dict[str, Any]:
    """Log device performance metrics.

    Requires X-API-Key and X-Device-ID headers.

    Expected payload:
    {
        "device_id": "device-123",
        "cpu_percent": 45.5,
        "memory_percent": 60.2,
        "disk_percent": 30.1,
        "network_latency_ms": 120.5,
        "transaction_count": 150,
        "transaction_volume": 5000.0,
        "error_rate": 0.5,
        "active_connections": 10,
        "queue_depth": 2,
        "collection_interval_seconds": 5,
        "extra_metrics": {...}
    }
    """
    try:
        # Resolve device_id if it's a string
        device_id_input = metrics.get("device_id")
        device_pk = device_id_input
        provenance_device = device

        if isinstance(device_id_input, str):
            # Look up the device to get the Integer PK
            from sqlalchemy import select

            result = db.execute(
                select(Device).where(Device.device_id == device_id_input)
            )
            found_device = result.scalar_one_or_none()
            if found_device:
                device_pk = found_device.id
                provenance_device = found_device
            else:
                # If device not found, we can't log metrics linked to it
                logger.warning(
                    f"Device not found for metrics logging: {device_id_input}"
                )
                return {
                    "success": False,
                    "message": f"Device {device_id_input} not found",
                }

        # Smart Filtering
        if device_id_input and not smart_filter.should_store(device_id_input, metrics):
            return {
                "success": True,
                "message": "Metrics filtered (no significant change)",
            }

        provenance = derive_provenance(provenance_device)
        device_metrics = models.DeviceMetrics(
            device_id=device_pk,
            cpu_percent=metrics.get("cpu_percent"),
            memory_percent=metrics.get("memory_percent"),
            disk_percent=metrics.get("disk_percent"),
            network_latency_ms=metrics.get("network_latency_ms"),
            transaction_count=metrics.get("transaction_count"),
            transaction_volume=metrics.get("transaction_volume"),
            error_rate=metrics.get("error_rate"),
            active_connections=metrics.get("active_connections"),
            queue_depth=metrics.get("queue_depth"),
            extra_metrics=metrics.get("extra_metrics"),
            provenance=provenance.value if provenance else None,
            collection_interval_seconds=metrics.get("collection_interval_seconds"),
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(device_metrics)
        db.commit()

        return {"success": True, "message": "Device metrics logged"}

    except Exception as e:
        logger.error(f"Error logging device metrics: {str(e)}")
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to log device metrics")


@router.post("/analytics/device-state-change", status_code=status.HTTP_201_CREATED)
async def log_device_state_change(
    state_change: Dict[str, Any],
    db: Session = Depends(get_db),
    current_user: Optional[TokenData] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Log device state changes.

    Expected payload:
    {
        "device_id": "device-123",
        "previous_state": "online",
        "new_state": "offline",
        "reason": "Network timeout",
        "metadata": {...}
    }
    """
    try:
        # Resolve device_id if it's a string
        device_id_input = state_change.get("device_id")
        device_pk = device_id_input
        provenance_device = None

        if isinstance(device_id_input, str):
            # Look up the device to get the Integer PK
            from sqlalchemy import select

            result = db.execute(
                select(Device).where(Device.device_id == device_id_input)
            )
            device = result.scalar_one_or_none()
            if device:
                device_pk = device.id
                provenance_device = device
            else:
                logger.warning(
                    f"Device not found for state change logging: {device_id_input}"
                )
                return {
                    "success": False,
                    "message": f"Device {device_id_input} not found",
                }

        provenance = derive_provenance(provenance_device)
        state_log = models.DeviceStateHistory(
            device_id=device_pk,
            previous_state=state_change.get("previous_state"),
            new_state=state_change.get("new_state"),
            changed_by=current_user.email if current_user else "system",
            reason=state_change.get("reason"),
            metadata=state_change.get("metadata"),
            provenance=provenance.value if provenance else None,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(state_log)
        db.commit()

        return {"success": True, "message": "State change logged"}

    except Exception as e:
        logger.error(f"Error logging state change: {str(e)}")
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to log state change")


@router.post("/analytics/job-outcome", status_code=status.HTTP_201_CREATED)
async def log_job_outcome(
    outcome: Dict[str, Any],
    db: Session = Depends(get_db),
    current_user: Optional[TokenData] = Depends(get_current_user),
) -> Dict[str, Any]:
    """Log job execution outcomes.

    Expected payload:
    {
        "job_id": "job-456",
        "job_type": "restart|update|health_check",
        "device_id": "device-123",
        "status": "success|failed|timeout|cancelled",
        "duration_ms": 5000,
        "error_code": "TIMEOUT_001",
        "error_message": "Device did not respond",
        "retry_count": 2,
        "initiated_by": "user@example.com",
        "metadata": {...}
    }
    """
    try:
        # Resolve provenance from the device when a device_id is supplied so
        # the job outcome row carries an immutable provenance snapshot.
        provenance = None
        device_id_input = outcome.get("device_id")
        if device_id_input:
            from sqlalchemy import select

            result = db.execute(
                select(Device).where(Device.device_id == device_id_input)
            )
            device = result.scalar_one_or_none()
            if device:
                derived = derive_provenance(device)
                provenance = derived.value if derived else None

        outcome_log = models.JobOutcome(
            job_id=outcome.get("job_id"),
            job_type=outcome.get("job_type"),
            device_id=outcome.get("device_id"),
            status=outcome.get("status"),
            duration_ms=outcome.get("duration_ms"),
            error_code=outcome.get("error_code"),
            error_message=outcome.get("error_message"),
            retry_count=outcome.get("retry_count", 0),
            initiated_by=outcome.get("initiated_by"),
            metadata=outcome.get("metadata"),
            provenance=provenance,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(outcome_log)
        db.commit()

        return {"success": True, "message": "Job outcome logged"}

    except Exception as e:
        logger.error(f"Error logging job outcome: {str(e)}")
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to log outcome")


# ==================== Analytics Query Endpoints ====================


@router.get("/analytics/user-activities")
async def get_user_activities(
    limit: int = Query(100, ge=1, le=1000),
    user_id: Optional[str] = None,
    activity_type: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Query user activities."""
    try:
        query = db.query(models.UserActivity).order_by(
            models.UserActivity.timestamp.desc()
        )

        if user_id:
            query = query.filter(models.UserActivity.user_id == user_id)
        if activity_type:
            query = query.filter(models.UserActivity.activity_type == activity_type)

        activities = query.limit(limit).all()

        return {
            "success": True,
            "count": len(activities),
            "activities": [
                {
                    "id": a.id,
                    "timestamp": a.timestamp.isoformat(),
                    "user_id": a.user_id,
                    "activity_type": a.activity_type,
                    "page_url": a.page_url,
                    "element_id": a.element_id,
                    "search_query": a.search_query,
                    "duration_ms": a.duration_ms,
                }
                for a in activities
            ],
        }
    except Exception as e:
        logger.error(f"Error querying user activities: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to query activities")


@router.get("/analytics/api-requests")
async def get_api_requests(
    limit: int = Query(100, ge=1, le=1000),
    endpoint: Optional[str] = None,
    min_response_time: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Query API request logs."""
    try:
        query = db.query(models.APIRequestLog).order_by(
            models.APIRequestLog.timestamp.desc()
        )

        if endpoint:
            query = query.filter(models.APIRequestLog.endpoint == endpoint)
        if min_response_time:
            query = query.filter(
                models.APIRequestLog.response_time_ms >= min_response_time
            )

        requests_data = query.limit(limit).all()

        return {
            "success": True,
            "count": len(requests_data),
            "requests": [
                {
                    "id": r.id,
                    "timestamp": r.timestamp.isoformat(),
                    "method": r.method,
                    "endpoint": r.endpoint,
                    "status_code": r.status_code,
                    "response_time_ms": r.response_time_ms,
                    "user_id": r.user_id,
                }
                for r in requests_data
            ],
        }
    except Exception as e:
        logger.error(f"Error querying API requests: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to query requests")


@router.get("/metrics/api-performance")
async def get_api_performance(
    hours: int = Query(24, ge=1, le=168),
    endpoint: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get API performance metrics."""
    try:
        cutoff_time = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            hours=hours
        )

        query = db.query(
            models.APIRequestLog.endpoint,
            func.count(models.APIRequestLog.id).label("request_count"),
            func.avg(models.APIRequestLog.response_time_ms).label("avg_response_time"),
            func.max(models.APIRequestLog.response_time_ms).label("max_response_time"),
            func.min(models.APIRequestLog.response_time_ms).label("min_response_time"),
        ).filter(models.APIRequestLog.timestamp >= cutoff_time)

        if endpoint:
            query = query.filter(models.APIRequestLog.endpoint == endpoint)

        results = query.group_by(models.APIRequestLog.endpoint).all()

        return {
            "success": True,
            "time_range_hours": hours,
            "metrics": [
                {
                    "endpoint": r.endpoint,
                    "request_count": r.request_count,
                    "avg_response_time_ms": round(r.avg_response_time, 2),
                    "max_response_time_ms": r.max_response_time,
                    "min_response_time_ms": r.min_response_time,
                }
                for r in results
            ],
        }
    except Exception as e:
        logger.error(f"Error fetching API performance: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to fetch metrics")


@router.get("/metrics/job-outcomes")
async def get_job_outcomes(
    hours: int = Query(24, ge=1, le=168),
    job_type: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get job outcome statistics."""
    try:
        cutoff_time = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            hours=hours
        )

        query = db.query(
            models.JobOutcome.job_type,
            models.JobOutcome.status,
            func.count(models.JobOutcome.id).label("count"),
            func.avg(models.JobOutcome.duration_ms).label("avg_duration"),
        ).filter(models.JobOutcome.timestamp >= cutoff_time)

        if job_type:
            query = query.filter(models.JobOutcome.job_type == job_type)

        results = query.group_by(
            models.JobOutcome.job_type, models.JobOutcome.status
        ).all()

        return {
            "success": True,
            "time_range_hours": hours,
            "outcomes": [
                {
                    "job_type": r.job_type,
                    "status": r.status,
                    "count": r.count,
                    "avg_duration_ms": (
                        round(r.avg_duration, 2) if r.avg_duration else None
                    ),
                }
                for r in results
            ],
        }
    except Exception as e:
        logger.error(f"Error fetching job outcomes: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to fetch outcomes")


@router.get("/metrics/error-trends")
async def get_error_trends(
    hours: int = Query(24, ge=1, le=168),
    category: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get error trend statistics."""
    try:
        cutoff_time = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            hours=hours
        )

        query = db.query(
            models.ErrorLog.category,
            models.ErrorLog.severity,
            func.count(models.ErrorLog.id).label("count"),
        ).filter(models.ErrorLog.timestamp >= cutoff_time)

        if category:
            query = query.filter(models.ErrorLog.category == category)

        results = query.group_by(
            models.ErrorLog.category, models.ErrorLog.severity
        ).all()

        return {
            "success": True,
            "time_range_hours": hours,
            "errors": [
                {
                    "category": r.category,
                    "severity": r.severity,
                    "count": r.count,
                }
                for r in results
            ],
        }
    except Exception as e:
        logger.error(f"Error fetching error trends: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to fetch trends")


@router.get("/metrics/device-state-history/{device_id}")
async def get_device_state_history(
    device_id: str,
    hours: int = Query(24, ge=1, le=720),
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get device state change history."""
    try:
        cutoff_time = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            hours=hours
        )

        history = (
            db.query(models.DeviceStateHistory)
            .filter(
                models.DeviceStateHistory.device_id == device_id,
                models.DeviceStateHistory.timestamp >= cutoff_time,
            )
            .order_by(models.DeviceStateHistory.timestamp.desc())
            .limit(1000)
            .all()
        )

        return {
            "success": True,
            "device_id": device_id,
            "time_range_hours": hours,
            "history": [
                {
                    "timestamp": h.timestamp.isoformat(),
                    "previous_state": h.previous_state,
                    "new_state": h.new_state,
                    "changed_by": h.changed_by,
                    "reason": h.reason,
                    "metadata": h.metadata,
                }
                for h in history
            ],
        }
    except Exception as e:
        logger.error(f"Error fetching device history: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to fetch history")


@router.get("/analytics/dashboard-metrics")
async def get_dashboard_metrics(
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get aggregated metrics for the dashboard."""
    try:
        # 1. CPU Usage - Get recent metrics
        # Fetch last 100 metrics to calculate averages
        recent_metrics = (
            db.query(models.DeviceMetrics)
            .order_by(models.DeviceMetrics.timestamp.desc())
            .limit(100)
            .all()
        )

        # Group by minute (simple approximation)
        cpu_by_minute: Dict[str, list[float]] = {}
        for m in recent_metrics:
            # Round to nearest minute
            time_key = m.timestamp.strftime("%H:%M")
            if time_key not in cpu_by_minute:
                cpu_by_minute[time_key] = []
            cpu_by_minute[time_key].append(float(m.cpu_percent or 0.0))

        # Calculate averages
        cpu_data: list[dict[str, Any]] = []
        for time_key, values in cpu_by_minute.items():
            cpu_data.append(
                {"time": time_key, "value": round(sum(values) / len(values), 1)}
            )

        # Sort by time and take last 12
        cpu_data.sort(key=lambda x: str(x["time"]))
        cpu_data = cpu_data[-12:]

        # 2. Active Alerts
        alerts = []

        # Offline events
        offline_events = (
            db.query(models.DeviceStateHistory)
            .filter(models.DeviceStateHistory.new_state == "offline")
            .order_by(models.DeviceStateHistory.timestamp.desc())
            .limit(5)
            .all()
        )

        for event in offline_events:
            alerts.append(
                {
                    "id": f"evt-{event.id}",
                    "message": f"Device {event.device_id} offline",
                    "timestamp": event.timestamp.isoformat(),
                    "type": "error",
                }
            )

        # Critical errors
        errors = (
            db.query(models.ErrorLog)
            .filter(models.ErrorLog.severity.in_(["critical", "error"]))
            .order_by(models.ErrorLog.timestamp.desc())
            .limit(5)
            .all()
        )

        for error in errors:
            alerts.append(
                {
                    "id": f"err-{error.id}",
                    "message": error.error_message,
                    "timestamp": error.timestamp.isoformat(),
                    "type": "critical",
                }
            )

        # Sort and limit
        alerts.sort(key=lambda x: x["timestamp"], reverse=True)

        return {"cpu": cpu_data, "alerts": alerts[:5]}

    except Exception as e:
        logger.error(f"Error fetching dashboard metrics: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to fetch dashboard metrics")


@router.get("/metrics/configuration-history/{device_id}")
async def get_configuration_history(
    device_id: str,
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get configuration change history for a device."""
    try:
        history = (
            db.query(models.ConfigurationHistory)
            .filter(
                models.ConfigurationHistory.entity_type == "device",
                models.ConfigurationHistory.entity_id == device_id,
            )
            .order_by(models.ConfigurationHistory.timestamp.desc())
            .limit(limit)
            .all()
        )

        return {
            "success": True,
            "device_id": device_id,
            "history": [
                {
                    "id": h.id,
                    "timestamp": h.timestamp.isoformat(),
                    "status": "success" if h.was_successful is not False else "failed",
                    "action_type": h.change_type or "configuration_update",
                    "title": h.change_reason or f"Updated {h.parameter_name}",
                    "details": h.new_value,
                    "config_version": (
                        h.new_value.get("version", "v1")
                        if isinstance(h.new_value, dict)
                        else "v1"
                    ),
                    "user": h.changed_by,
                }
                for h in history
            ],
        }
    except Exception as e:
        logger.error(f"Error fetching configuration history: {str(e)}")
        raise HTTPException(
            status_code=500, detail="Failed to fetch configuration history"
        )


@router.delete("/metrics/configuration-history/{history_id}")
async def delete_configuration_history_item(
    history_id: int,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Delete a specific configuration history record."""
    try:
        record = (
            db.query(models.ConfigurationHistory)
            .filter(models.ConfigurationHistory.id == history_id)
            .first()
        )

        if not record:
            raise HTTPException(status_code=404, detail="History record not found")

        db.delete(record)
        db.commit()

        return {"success": True, "message": "History record deleted"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting configuration history: {str(e)}")
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to delete history record")
