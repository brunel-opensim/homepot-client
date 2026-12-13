"""AI Analytics Service - Data aggregation and pattern analysis.

This service queries the analytics tables and provides aggregated insights
for ML models and predictive features.
"""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Dict, Optional
from typing import cast as typing_cast

from sqlalchemy import String, and_, case, cast, func, select

from homepot.app.models.AnalyticsModel import (
    DeviceMetrics,
    ErrorLog,
    JobOutcome,
    PushNotificationLog,
    SiteOperatingSchedule,
)
from homepot.database import get_database_service
from homepot.models import Device

logger = logging.getLogger(__name__)


def _analytics_config() -> Dict[str, Any]:
    """Return the ``analytics`` section of ``ai/config.yaml`` (``{}`` if absent)."""
    from .config import load_ai_config

    return load_ai_config().get("analytics", {}) or {}


class AIAnalyticsService:
    """Service for aggregating analytics data for AI/ML features."""

    @staticmethod
    async def get_device_performance_trends(
        device_id: str,
        days: int = 30,
    ) -> Dict[str, Any]:
        """Analyze device performance trends over time.

        Args:
            device_id: Public device identifier (string)
            days: Number of days to analyze (default: 30)

        Returns:
            Dict containing performance metrics, trends, and health score
        """
        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:

                # DeviceMetrics.device_id is Integer FK to devices.id;
                # resolve the string device_id first.
                int_id_result = await session.execute(
                    select(Device.id).where(Device.device_id == device_id)
                )
                device_int_id = int_id_result.scalar_one_or_none()
                if device_int_id is None:
                    return {
                        "device_id": device_id,
                        "status": "no_data",
                        "message": "Device not found",
                    }

                cutoff_date = datetime.now(timezone.utc).replace(
                    tzinfo=None
                ) - timedelta(days=days)

                # Get recent metrics
                rows = await session.execute(
                    select(DeviceMetrics)
                    .where(
                        and_(
                            DeviceMetrics.device_id == device_int_id,
                            DeviceMetrics.timestamp >= cutoff_date,
                        )
                    )
                    .order_by(DeviceMetrics.timestamp.desc())
                    .limit(1000)
                )
                metrics = rows.scalars().all()

                if not metrics:
                    return {
                        "device_id": device_id,
                        "status": "no_data",
                        "message": "No metrics available for analysis",
                    }

                # Calculate aggregates
                avg_cpu = float(sum(m.cpu_percent or 0 for m in metrics) / len(metrics))
                avg_memory = float(
                    sum(m.memory_percent or 0 for m in metrics) / len(metrics)
                )
                avg_disk = float(
                    sum(m.disk_percent or 0 for m in metrics) / len(metrics)
                )

                tx_volumes = [
                    m.transaction_volume
                    for m in metrics
                    if m.transaction_volume is not None
                ]
                avg_tx_volume = (
                    float(sum(tx_volumes) / len(tx_volumes)) if tx_volumes else None
                )

                active_conns = [
                    m.active_connections
                    for m in metrics
                    if m.active_connections is not None
                ]
                avg_active_conns = (
                    float(sum(active_conns) / len(active_conns))
                    if active_conns
                    else None
                )

                queue_depths = [
                    m.queue_depth for m in metrics if m.queue_depth is not None
                ]
                avg_queue_depth = (
                    float(sum(queue_depths) / len(queue_depths))
                    if queue_depths
                    else None
                )

                # Detect trends (simple linear regression on recent data)
                recent_cpu = [m.cpu_percent or 0 for m in metrics[:100]]
                cpu_trend = "increasing" if recent_cpu[0] > recent_cpu[-1] else "stable"

                # Calculate health score (0-100); penalty caps come from
                # ``analytics.health_score_penalty_caps`` in ai/config.yaml.
                caps = _analytics_config().get("health_score_penalty_caps", {}) or {}
                health_score = 100.0
                health_score -= min(avg_cpu, float(caps.get("cpu", 30)))
                health_score -= min(avg_memory, float(caps.get("memory", 30)))
                health_score -= min(avg_disk / 2, float(caps.get("disk", 20)))

                result: Dict[str, Any] = {
                    "device_id": device_id,
                    "period_days": days,
                    "metrics": {
                        "avg_cpu_percent": round(avg_cpu, 2),
                        "avg_memory_percent": round(avg_memory, 2),
                        "avg_disk_percent": round(avg_disk, 2),
                        "sample_count": len(metrics),
                    },
                    "trends": {
                        "cpu": cpu_trend,
                    },
                    "health_score": round(max(0, health_score), 2),
                    "analysis_timestamp": datetime.now(timezone.utc)
                    .replace(tzinfo=None)
                    .isoformat(),
                }

                if avg_tx_volume is not None:
                    result["metrics"]["avg_transaction_volume"] = round(
                        avg_tx_volume, 2
                    )
                if avg_active_conns is not None:
                    result["metrics"]["avg_active_connections"] = round(
                        avg_active_conns, 1
                    )
                if avg_queue_depth is not None:
                    result["metrics"]["avg_queue_depth"] = round(avg_queue_depth, 1)

                return result

        except Exception as e:
            logger.error(f"Failed to analyze device performance: {e}", exc_info=True)
            return {"device_id": device_id, "status": "error", "message": str(e)}

    async def get_state_stability_analysis(
        self,
        device_id: str,
        hours: int = 1,
    ) -> Dict[str, Any]:
        """Analyze state transition stability over recent health checks.

        Counts healthy<->unhealthy transitions (flapping) over the given
        window.  Returns a stability_score (0.0-1.0) where 1.0 means fully
        stable (no transitions) and 0.0 means highly unstable.

        Args:
            device_id: Public device identifier (string)
            hours: Look-back window in hours (default: 1)

        Returns:
            Dict with stability_score and transition count
        """
        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:
                from homepot.models import Device, HealthCheck

                device = (
                    await session.execute(
                        select(Device).where(Device.device_id == device_id)
                    )
                ).scalar_one_or_none()
                if not device:
                    return {"status": "no_data", "stability_score": 1.0}

                cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
                    hours=hours
                )
                result = await session.execute(
                    select(HealthCheck)
                    .where(
                        HealthCheck.device_id == device.id,
                        HealthCheck.timestamp >= cutoff,
                    )
                    .order_by(HealthCheck.timestamp.desc())
                    .limit(50)
                )
                checks = result.scalars().all()

                if len(checks) < 2:
                    return {"status": "no_data", "stability_score": 1.0}

                ordered = sorted(checks, key=lambda c: c.timestamp)
                flapping = sum(
                    1
                    for i in range(1, len(ordered))
                    if ordered[i].is_healthy != ordered[i - 1].is_healthy
                )

                # Stability score: 1.0 (no transitions) to 0.0 (max flapping)
                # 5+ transitions → 0.0, 0 transitions → 1.0
                stability_score = max(0.0, 1.0 - (flapping / 10.0))

                return {
                    "stability_score": round(stability_score, 2),
                    "transition_count": flapping,
                    "sample_count": len(checks),
                }
        except Exception as e:
            logger.error(f"Failed to analyze state stability: {e}", exc_info=True)
            return {"status": "error", "message": str(e)}

    async def get_health_score_history(
        self,
        device_id: str,
        days: int = 3,
    ) -> Dict[str, Any]:
        """Return the average health score over recent metrics.

        Wraps get_device_performance_trends and extracts the health_score
        field for use by the FailurePredictor.

        Args:
            device_id: Public device identifier (string)
            days: Number of days to analyze (default: 3)

        Returns:
            Dict with avg_health_score
        """
        try:
            trends = await self.get_device_performance_trends(device_id, days=days)
            if trends.get("status") == "error" or trends.get("status") == "no_data":
                return {"status": trends.get("status", "no_data")}

            health_score = trends.get("health_score", 100.0)
            return {"avg_health_score": health_score}
        except Exception as e:
            logger.error(f"Failed to get health score history: {e}", exc_info=True)
            return {"status": "error", "message": str(e)}

    @staticmethod
    async def get_push_notification_analytics(
        device_id: Optional[str] = None,
        days: int = 7,
    ) -> Dict[str, Any]:
        """Analyze push notification delivery performance.

        Args:
            device_id: Optional device identifier to filter by
            days: Number of days to analyze (default: 7)

        Returns:
            Dict containing delivery rates, latency stats, and failure breakdown
        """
        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:
                cutoff_date = datetime.now(timezone.utc).replace(
                    tzinfo=None
                ) - timedelta(days=days)

                # Base query conditions
                conditions = [PushNotificationLog.sent_at >= cutoff_date]
                if device_id:
                    # Device filtering disabled due to schema mismatch
                    # conditions.append(PushNotificationLog.device_id == device_id)
                    pass

                # 1. Overall Stats
                stats_query = select(
                    func.count(PushNotificationLog.id).label("total"),
                    func.sum(
                        case((PushNotificationLog.status == "delivered", 1), else_=0)
                    ).label("delivered"),
                    func.sum(
                        case((PushNotificationLog.status == "failed", 1), else_=0)
                    ).label("failed"),
                    func.avg(PushNotificationLog.latency_ms).label("avg_latency"),
                ).where(and_(*conditions))

                stats_result = await session.execute(stats_query)
                total, delivered, failed, avg_latency = stats_result.one()

                total = total or 0
                delivered = delivered or 0
                failed = failed or 0
                delivery_rate = (delivered / total * 100) if total > 0 else 0.0

                # 2. Provider Breakdown
                provider_query = (
                    select(
                        PushNotificationLog.provider, func.count(PushNotificationLog.id)
                    )
                    .where(and_(*conditions))
                    .group_by(PushNotificationLog.provider)
                )
                provider_result = await session.execute(provider_query)
                provider_stats = {
                    row[0]: row[1] for row in provider_result.all() if row[0]
                }

                # 3. Error Breakdown
                error_query = (
                    select(
                        PushNotificationLog.error_code,
                        func.count(PushNotificationLog.id),
                    )
                    .where(
                        and_(
                            *conditions,
                            PushNotificationLog.status == "failed",
                            PushNotificationLog.error_code.isnot(None),
                        )
                    )
                    .group_by(PushNotificationLog.error_code)
                )
                error_result = await session.execute(error_query)
                error_stats = {row[0]: row[1] for row in error_result.all()}

                return {
                    "period_days": days,
                    "device_id": device_id,
                    "summary": {
                        "total_sent": total,
                        "delivered": delivered,
                        "failed": failed,
                        "delivery_rate_percent": round(delivery_rate, 2),
                        "avg_latency_ms": round(avg_latency or 0, 2),
                    },
                    "provider_breakdown": provider_stats,
                    "failure_reasons": error_stats,
                    "analysis_timestamp": datetime.now(timezone.utc)
                    .replace(tzinfo=None)
                    .isoformat(),
                }

        except Exception as e:
            # Log full exception details on the server, but do not expose them to clients
            logger.error(f"Error analyzing push notifications: {e}", exc_info=True)
            return {
                "status": "error",
                "message": "Failed to analyze push notification analytics.",
                "timestamp": datetime.now(timezone.utc)
                .replace(tzinfo=None)
                .isoformat(),
            }

    @staticmethod
    async def get_system_health_summary(window_minutes: int = 15) -> Dict[str, Any]:
        """Get a high-level summary of system health.

        Args:
            window_minutes: Time window to consider for 'active' status.

        Returns:
            Dict containing system health stats.
        """
        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:
                cutoff_time = datetime.now(timezone.utc).replace(
                    tzinfo=None
                ) - timedelta(minutes=window_minutes)

                # 1. Active Devices Count
                # Count distinct device_ids in metrics table in last window
                result = await session.execute(
                    select(func.count(func.distinct(DeviceMetrics.device_id))).where(
                        DeviceMetrics.timestamp >= cutoff_time
                    )
                )
                active_devices = result.scalar() or 0

                # 2. Critical Devices (High CPU or Error Rate)
                # Find devices with ANY metric > threshold in last window
                analytics_cfg = _analytics_config()
                critical_cpu = float(analytics_cfg.get("critical_cpu_percent", 80))
                critical_error_rate = float(
                    analytics_cfg.get("critical_error_rate", 0.1)
                )
                result = await session.execute(
                    select(func.distinct(DeviceMetrics.device_id)).where(
                        and_(
                            DeviceMetrics.timestamp >= cutoff_time,
                            (DeviceMetrics.cpu_percent > critical_cpu)
                            | (DeviceMetrics.error_rate > critical_error_rate),
                        )
                    )
                )
                critical_devices = result.scalars().all()

                # 3. Recent Errors Count
                result = await session.execute(
                    select(func.count(ErrorLog.id)).where(
                        ErrorLog.timestamp >= cutoff_time
                    )
                )
                recent_errors = result.scalar() or 0

                return {
                    "status": "ok",
                    "timestamp": datetime.now(timezone.utc)
                    .replace(tzinfo=None)
                    .isoformat(),
                    "active_devices_count": active_devices,
                    "critical_devices_count": len(critical_devices),
                    "critical_device_ids": list(critical_devices),
                    "recent_error_count": recent_errors,
                    "window_minutes": window_minutes,
                }

        except Exception as e:
            logger.error(f"Failed to get system summary: {e}")
            return {"status": "error", "message": str(e)}

    @staticmethod
    async def get_configuration_impact_analysis(
        site_id: str,
        days: int = 14,
    ) -> Dict[str, Any]:
        """Analyze the impact of configuration changes on device performance.

        Args:
            site_id: Site identifier
            days: Number of days to analyze

        Returns:
            Dict containing impact analysis
        """
        # TODO: Implement actual analysis
        return {
            "site_id": site_id,
            "period_days": days,
            "impact_score": 0.0,
            "correlated_issues": [],
            "recommendation": "No significant impact detected",
        }

    @staticmethod
    async def get_job_outcome_patterns(
        site_id: Optional[str] = None,
        days: int = 30,
    ) -> Dict[str, Any]:
        """Analyze job outcome patterns to identify success factors.

        Args:
            site_id: Optional site filter
            days: Number of days to analyze

        Returns:
            Dict with success rates, failure patterns, optimal timing
        """
        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:
                cutoff_date = datetime.now(timezone.utc).replace(
                    tzinfo=None
                ) - timedelta(days=days)

                # Build query
                query = select(JobOutcome).where(JobOutcome.timestamp >= cutoff_date)
                # if site_id:
                #     query = query.where(JobOutcome.site_id == site_id)

                result = await session.execute(query)
                outcomes = result.scalars().all()

                if not outcomes:
                    return {"status": "no_data", "message": "No job outcomes available"}

                # Calculate success rate
                total_jobs = len(outcomes)
                successful_jobs = sum(1 for o in outcomes if o.status == "completed")
                success_rate = (successful_jobs / total_jobs) * 100

                # Analyze by hour of day
                hourly_success = {}
                for outcome in outcomes:
                    hour = outcome.timestamp.hour
                    if hour not in hourly_success:
                        hourly_success[hour] = {"total": 0, "success": 0}
                    hourly_success[hour]["total"] += 1
                    if outcome.status == "completed":
                        hourly_success[hour]["success"] += 1

                # Find optimal hours (thresholds: ``analytics.optimal_hours``)
                optimal_cfg = _analytics_config().get("optimal_hours", {}) or {}
                min_jobs = int(optimal_cfg.get("min_jobs", 5))
                min_success = float(optimal_cfg.get("min_success_percent", 90))
                optimal_hours = []
                for hour, stats in hourly_success.items():
                    if stats["total"] >= min_jobs:
                        rate = (stats["success"] / stats["total"]) * 100
                        if rate >= min_success:
                            optimal_hours.append(
                                {
                                    "hour": hour,
                                    "success_rate": round(rate, 2),
                                    "sample_size": stats["total"],
                                }
                            )

                optimal_hours.sort(key=lambda x: x["success_rate"], reverse=True)

                # Analyze failure reasons
                failed_jobs = [o for o in outcomes if o.status == "failed"]
                failure_patterns: Dict[str, int] = {}
                for job in failed_jobs:
                    reason = str(job.error_message or "unknown")
                    failure_patterns[reason] = failure_patterns.get(reason, 0) + 1

                return {
                    "site_id": site_id,
                    "period_days": days,
                    "summary": {
                        "total_jobs": total_jobs,
                        "successful": successful_jobs,
                        "failed": total_jobs - successful_jobs,
                        "success_rate": round(success_rate, 2),
                    },
                    "optimal_hours": optimal_hours[:5],  # Top 5
                    "failure_patterns": failure_patterns,
                    "analysis_timestamp": datetime.now(timezone.utc)
                    .replace(tzinfo=None)
                    .isoformat(),
                }

        except Exception as e:
            logger.error(f"Failed to analyze job patterns: {e}", exc_info=True)
            return {"status": "error", "message": str(e)}

    @staticmethod
    async def get_optimal_scheduling_windows(
        site_id: str,
        day_of_week: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Get optimal time windows for job scheduling based on site schedule.

        Args:
            site_id: Site identifier
            day_of_week: Optional day filter (0=Monday, 6=Sunday)

        Returns:
            Dict with recommended scheduling windows, avoiding peak/maintenance
        """
        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:
                # Get site schedules
                query = select(SiteOperatingSchedule).where(
                    SiteOperatingSchedule.site_id == site_id
                )
                if day_of_week is not None:
                    query = query.where(
                        SiteOperatingSchedule.day_of_week == day_of_week
                    )

                result = await session.execute(
                    query.order_by(SiteOperatingSchedule.day_of_week)
                )
                schedules = result.scalars().all()

                if not schedules:
                    return {
                        "site_id": site_id,
                        "status": "no_schedule",
                        "message": "No operating schedule configured for site",
                    }

                recommendations = []
                day_names = [
                    "Monday",
                    "Tuesday",
                    "Wednesday",
                    "Thursday",
                    "Friday",
                    "Saturday",
                    "Sunday",
                ]

                for schedule in schedules:
                    if schedule.is_closed:
                        recommendations.append(
                            {
                                "day": day_names[schedule.day_of_week],
                                "day_of_week": schedule.day_of_week,
                                "status": "closed",
                                "recommendation": "Avoid - site closed",
                            }
                        )
                        continue

                    # Calculate optimal windows
                    open_hour = schedule.open_time.hour if schedule.open_time else 8
                    close_hour = schedule.close_time.hour if schedule.close_time else 22
                    peak_start = (
                        schedule.peak_hours_start.hour
                        if schedule.peak_hours_start
                        else 12
                    )
                    peak_end = (
                        schedule.peak_hours_end.hour if schedule.peak_hours_end else 14
                    )

                    # Recommend: 1 hour after open, or 1 hour after peak ends
                    optimal_windows = []

                    # Early morning window (after opening, before peak)
                    if open_hour + 1 < peak_start:
                        optimal_windows.append(
                            {
                                "start": f"{open_hour + 1:02d}:00",
                                "end": f"{peak_start:02d}:00",
                                "reason": "Low traffic - after opening",
                            }
                        )

                    # Evening window (after peak, before closing)
                    if peak_end + 1 < close_hour - 1:
                        optimal_windows.append(
                            {
                                "start": f"{peak_end + 1:02d}:00",
                                "end": f"{close_hour - 1:02d}:00",
                                "reason": "Low traffic - after peak hours",
                            }
                        )

                    # Late night (if open late)
                    if close_hour >= 22:
                        optimal_windows.append(
                            {
                                "start": f"{close_hour - 2:02d}:00",
                                "end": f"{close_hour:02d}:00",
                                "reason": "Minimal traffic - near closing",
                            }
                        )

                    recommendations.append(
                        {
                            "day": day_names[schedule.day_of_week],
                            "day_of_week": schedule.day_of_week,
                            "status": "open",
                            "optimal_windows": optimal_windows,
                            "is_maintenance_window": schedule.is_maintenance_window,
                        }
                    )

                return {
                    "site_id": site_id,
                    "recommendations": recommendations,
                    "analysis_timestamp": datetime.now(timezone.utc)
                    .replace(tzinfo=None)
                    .isoformat(),
                }

        except Exception as e:
            logger.error(f"Failed to get scheduling windows: {e}", exc_info=True)
            return {"site_id": site_id, "status": "error", "message": str(e)}

    @staticmethod
    async def get_ai_action_reliability(
        action_type: Optional[str] = None,
        days: int = 30,
        os_family: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Compute per-action-type reliability metrics from AIActionOutcome.

        Returns proposal acceptance rate, execution success rate, verified
        improvement rate, and rollback effectiveness for each action type.
        Only plans targeting a paired device (``pending``, ``active`` or
        ``suspended``) are assessed; plans targeting an unpaired or purged
        device are excluded. When ``os_family`` is specified, only plans
        targeting devices of that OS family are included. Each action type
        also includes a ``by_os`` breakdown so callers can inspect per-OS
        reliability.
        """
        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:
                from sqlalchemy import select
                from sqlalchemy.orm import selectinload

                from homepot.app.models.AnalyticsModel import (
                    AIActionPlan,
                )
                from homepot.app.schemas.os_capabilities import os_family as _os_family
                from homepot.models import PAIRED_LIFECYCLE_STATES, Device

                # Build device_id -> os_family lookup for paired devices only.
                # Unpaired devices are retained (audit/re-enrol) but must not
                # pollute reliability metrics; purged devices have no row.
                device_os_map: Dict[str, Optional[str]] = {}
                paired_device_ids: set = set()
                try:
                    devs = await session.execute(
                        select(Device).where(
                            Device.lifecycle_state.in_(PAIRED_LIFECYCLE_STATES)
                        )
                    )
                    for dev in devs.scalars().all():
                        paired_device_ids.add(dev.device_id)
                        device_os_map[typing_cast(str, dev.device_id)] = _os_family(
                            typing_cast(Optional[str], dev.os_details)
                        )
                except Exception:
                    pass

                cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
                    days=days
                )

                plans_stmt = (
                    select(AIActionPlan)
                    .where(AIActionPlan.created_at >= cutoff)
                    .options(
                        selectinload(AIActionPlan.steps),
                        selectinload(AIActionPlan.approvals),
                        selectinload(AIActionPlan.outcome),
                    )
                )
                plans_result = await session.execute(plans_stmt)
                plans = plans_result.scalars().all()
                assessed_plans = 0

                stats: Dict[str, Dict[str, Any]] = {}
                os_stats: Dict[str, Dict[str, Dict[str, Any]]] = {}

                def _ensure_action(at: str) -> None:
                    if at not in stats:
                        stats[at] = {
                            "proposed": 0,
                            "approved": 0,
                            "rejected": 0,
                            "executed": 0,
                            "succeeded": 0,
                            "failed": 0,
                            "rolled_back": 0,
                            "verified_improvement": 0,
                        }
                    if at not in os_stats:
                        os_stats[at] = {}

                def _ensure_os(at: str, osf: Optional[str]) -> None:
                    key = osf or "unknown"
                    if key not in os_stats[at]:
                        os_stats[at][key] = {
                            "proposed": 0,
                            "approved": 0,
                            "rejected": 0,
                            "executed": 0,
                            "succeeded": 0,
                            "failed": 0,
                            "rolled_back": 0,
                            "verified_improvement": 0,
                        }

                for plan in plans:
                    plan_os: Optional[str] = None
                    target_device = None
                    for step in plan.steps:
                        if step.target_device_id:
                            target_device = step.target_device_id
                            plan_os = device_os_map.get(step.target_device_id)
                            break

                    # Skip plans targeting purged (no row) or unpaired devices.
                    # Only paired devices are part of the assessed fleet.
                    if (
                        target_device is not None
                        and target_device not in paired_device_ids
                    ):
                        continue

                    # Filter by os_family if specified
                    if os_family is not None and plan_os != os_family:
                        continue

                    assessed_plans += 1

                    for step in plan.steps:
                        at = step.action
                        if action_type is not None and at != action_type:
                            continue
                        _ensure_action(at)
                        _ensure_os(at, plan_os)
                        stats[at]["proposed"] += 1
                        os_stats[at][plan_os or "unknown"]["proposed"] += 1

                    for approval in plan.approvals:
                        for step in plan.steps:
                            at = step.action
                            if action_type is not None and at != action_type:
                                continue
                            _ensure_action(at)
                            _ensure_os(at, plan_os)
                            if approval.decision == "approved":
                                stats[at]["approved"] += 1
                                os_stats[at][plan_os or "unknown"]["approved"] += 1
                            elif approval.decision == "rejected":
                                stats[at]["rejected"] += 1
                                os_stats[at][plan_os or "unknown"]["rejected"] += 1

                    if plan.outcome is not None:
                        outcome = plan.outcome
                        for step in plan.steps:
                            at = step.action
                            if action_type is not None and at != action_type:
                                continue
                            _ensure_action(at)
                            _ensure_os(at, plan_os)
                            if plan.status in (
                                "executing",
                                "succeeded",
                                "failed",
                                "rolled_back",
                            ):
                                stats[at]["executed"] += 1
                                os_stats[at][plan_os or "unknown"]["executed"] += 1
                            if plan.status == "succeeded":
                                stats[at]["succeeded"] += 1
                                os_stats[at][plan_os or "unknown"]["succeeded"] += 1
                            if plan.status == "failed":
                                stats[at]["failed"] += 1
                                os_stats[at][plan_os or "unknown"]["failed"] += 1
                            if outcome.rolled_back:
                                stats[at]["rolled_back"] += 1
                                os_stats[at][plan_os or "unknown"]["rolled_back"] += 1
                            if outcome.verified:
                                stats[at]["verified_improvement"] += 1
                                os_stats[at][plan_os or "unknown"][
                                    "verified_improvement"
                                ] += 1

                result: Dict[str, Any] = {}
                for at, s in stats.items():
                    proposed = s["proposed"] or 1
                    executed = s["executed"] or 1
                    by_os_result: Dict[str, Any] = {}
                    for osf, os_s in os_stats.get(at, {}).items():
                        os_proposed = os_s["proposed"] or 1
                        os_executed = os_s["executed"] or 1
                        by_os_result[osf] = {
                            "counts": os_s,
                            "rates": {
                                "proposal_acceptance": round(
                                    os_s["approved"] / os_proposed, 4
                                ),
                                "execution_success": round(
                                    os_s["succeeded"] / os_executed, 4
                                ),
                                "verified_improvement": round(
                                    os_s["verified_improvement"] / os_executed, 4
                                ),
                                "rollback_rate": round(
                                    os_s["rolled_back"] / os_executed, 4
                                ),
                            },
                        }
                    result[at] = {
                        "counts": s,
                        "rates": {
                            "proposal_acceptance": round(s["approved"] / proposed, 4),
                            "execution_success": round(s["succeeded"] / executed, 4),
                            "verified_improvement": round(
                                s["verified_improvement"] / executed, 4
                            ),
                            "rollback_rate": round(s["rolled_back"] / executed, 4),
                        },
                        "by_os": by_os_result,
                    }

                return {
                    "period_days": days,
                    "action_types": result,
                    "total_plans": assessed_plans,
                }
        except Exception as e:
            logger.error("Failed to compute AI action reliability: %s", e)
            return {"status": "error", "message": str(e)}

    @staticmethod
    async def get_confidence_calibration(
        days: int = 30,
        buckets: int = 5,
        os_family: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Compare the trust score recorded at proposal time with the actual outcome.

        Autonomy thresholds can be tuned against reality (D15). Plans are grouped
        into ``buckets`` bands by their recorded ``trust_score`` (0..1). For
        each band we report how many plans were created and how many of them
        ultimately succeeded, plus the gap between the average trust score and
        the observed success rate.

        When ``os_family`` is specified, only plans targeting devices of that
        OS family are included. Only plans targeting a paired device
        (``pending``, ``active`` or ``suspended``) are assessed; unpaired and
        purged targets are excluded. The response also includes a ``by_os``
        breakdown so callers can inspect per-OS calibration.
        """
        _BAND_LABELS = {
            0: "Low Trust",
            1: "Low-Medium Trust",
            2: "Medium Trust",
            3: "Medium-High Trust",
            4: "High Trust",
        }

        def _empty_band(lo: float, hi: float, idx: int) -> Dict[str, Any]:
            return {
                "label": _BAND_LABELS.get(idx, f"Band {idx}"),
                "trust_min": lo,
                "trust_max": hi,
                "plans": 0,
                "succeeded": 0,
                "failed": 0,
                "trust_sum": 0.0,
            }

        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:
                from sqlalchemy import select
                from sqlalchemy.orm import selectinload

                from homepot.app.models.AnalyticsModel import AIActionPlan
                from homepot.app.schemas.os_capabilities import os_family as _os_family
                from homepot.models import PAIRED_LIFECYCLE_STATES, Device

                # Build device_id -> os_family lookup for paired devices only.
                # Unpaired devices are retained (audit/re-enrol) but must not
                # pollute calibration; purged devices have no row.
                device_os_map: Dict[str, Optional[str]] = {}
                paired_device_ids: set = set()
                try:
                    devs = await session.execute(
                        select(Device).where(
                            Device.lifecycle_state.in_(PAIRED_LIFECYCLE_STATES)
                        )
                    )
                    for dev in devs.scalars().all():
                        paired_device_ids.add(dev.device_id)
                        device_os_map[typing_cast(str, dev.device_id)] = _os_family(
                            typing_cast(Optional[str], dev.os_details)
                        )
                except Exception:
                    pass

                cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
                    days=days
                )
                plans_result = await session.execute(
                    select(AIActionPlan)
                    .where(AIActionPlan.created_at >= cutoff)
                    .options(
                        selectinload(AIActionPlan.steps),
                        selectinload(AIActionPlan.outcome),
                    )
                )
                plans = plans_result.scalars().all()
                assessed_plans = 0

                step = 1.0 / buckets

                def _make_bands() -> Dict[str, Dict[str, Any]]:
                    bands: Dict[str, Dict[str, Any]] = {}
                    for i in range(buckets):
                        lo = round(i * step, 4)
                        hi = round((i + 1) * step, 4)
                        key = f"{lo:.2f}-{hi:.2f}"
                        bands[key] = _empty_band(lo, hi, i)
                    return bands

                # Fleet-wide bands
                bands = _make_bands()
                # Per-OS bands
                os_bands: Dict[str, Dict[str, Dict[str, Any]]] = {}

                for plan in plans:
                    trust_score = plan.trust_score
                    score: float = (
                        0.5 if trust_score is None else typing_cast(float, trust_score)
                    )
                    score = max(0.0, min(1.0, score))
                    idx = min(buckets - 1, int(score / step))
                    lo = round(idx * step, 4)
                    hi = round((idx + 1) * step, 4)
                    key = f"{lo:.2f}-{hi:.2f}"

                    # Resolve OS from the first step's target device
                    plan_os: Optional[str] = None
                    target_device = None
                    for step_obj in plan.steps:
                        if step_obj.target_device_id:
                            target_device = step_obj.target_device_id
                            plan_os = device_os_map.get(step_obj.target_device_id)
                            break

                    # Skip plans targeting purged (no row) or unpaired devices.
                    if (
                        target_device is not None
                        and target_device not in paired_device_ids
                    ):
                        continue

                    # Filter by os_family if specified
                    if os_family is not None and plan_os != os_family:
                        continue

                    assessed_plans += 1

                    os_key = plan_os or "unknown"
                    os_bands.setdefault(os_key, _make_bands())

                    for b in (bands, os_bands[os_key]):
                        band = b[key]
                        band["plans"] += 1
                        band["trust_sum"] += score
                        if plan.status == "succeeded":
                            band["succeeded"] += 1
                        elif plan.status in ("failed", "rolled_back"):
                            band["failed"] += 1

                def _finalize(bands_dict: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
                    result = {}
                    for key, band in bands_dict.items():
                        plans_n = band["plans"] or 1
                        observed = band["succeeded"] / plans_n if band["plans"] else 0.0
                        avg_trust = (
                            band["trust_sum"] / plans_n if band["plans"] else 0.0
                        )
                        result[key] = {
                            "label": band["label"],
                            "trust_min": band["trust_min"],
                            "trust_max": band["trust_max"],
                            "plans": band["plans"],
                            "succeeded": band["succeeded"],
                            "failed": band["failed"],
                            "avg_trust_score": round(avg_trust, 4),
                            "observed_success_rate": round(observed, 4),
                            "calibration_gap": round(avg_trust - observed, 4),
                        }
                    return result

                result_bands = _finalize(bands)
                by_os_result = {osf: _finalize(obs) for osf, obs in os_bands.items()}

                return {
                    "period_days": days,
                    "buckets": buckets,
                    "bands": result_bands,
                    "by_os": by_os_result,
                    "os_family": os_family,
                    "total_plans": assessed_plans,
                }
        except Exception as e:
            logger.error("Failed to compute confidence calibration: %s", e)
            return {"status": "error", "message": str(e)}

    @staticmethod
    async def get_error_frequency_analysis(
        device_id: str,
        days: int = 7,
    ) -> Dict[str, Any]:
        """Analyze error frequency and patterns."""
        try:
            db_service = await get_database_service()
            async with db_service.get_session() as session:
                cutoff_date = datetime.now(timezone.utc).replace(
                    tzinfo=None
                ) - timedelta(days=days)

                filters = [ErrorLog.timestamp >= cutoff_date]
                if device_id:
                    quoted_id = f'"{device_id}"'
                    filters.append(
                        cast(ErrorLog.context["original_device_id"], String)
                        == quoted_id
                    )

                result = await session.execute(
                    select(ErrorLog)
                    .where(and_(*filters))
                    .order_by(ErrorLog.timestamp.desc())
                )
                errors = result.scalars().all()

                if device_id and not errors:
                    # Fallback for unquoted ID
                    filters_fallback = [ErrorLog.timestamp >= cutoff_date]
                    filters_fallback.append(
                        cast(ErrorLog.context["original_device_id"], String)
                        == device_id
                    )
                    result = await session.execute(
                        select(ErrorLog)
                        .where(and_(*filters_fallback))
                        .order_by(ErrorLog.timestamp.desc())
                    )
                    errors = result.scalars().all()

                if not errors:
                    return {"status": "no_errors", "error_rate_per_day": 0}

                error_rate = len(errors) / days

                return {
                    "error_rate_per_day": round(error_rate, 2),
                    "total_errors": len(errors),
                    "period_days": days,
                }
        except Exception as e:
            logger.error(f"Failed to analyze errors: {e}")
            return {"status": "error", "message": str(e)}
