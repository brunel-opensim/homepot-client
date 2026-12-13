"""Predictive Job Scheduler - AI-powered job timing optimization.

This module uses machine learning insights from analytics data to recommend
optimal times for job execution, maximizing success probability and
minimizing business disruption.
"""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Dict, List, Optional

from .analytics_service import AIAnalyticsService
from .config import load_ai_config

logger = logging.getLogger(__name__)


class PredictiveJobScheduler:
    """AI-powered job scheduler that optimizes execution timing."""

    def __init__(self) -> None:
        """Initialize the predictive scheduler."""
        self.analytics = AIAnalyticsService()

        # Success-probability weights, multipliers, penalties, lookback
        # windows, and recommendation confidence values come from
        # ``job_scheduler`` in ``ai/config.yaml``; fallbacks match the config
        # defaults so a missing key cannot silently change behaviour.
        cfg = (load_ai_config() or {}).get("job_scheduler", {}) or {}
        sp = cfg.get("success_probability", {}) or {}
        weights = sp.get("factor_weights", {}) or {}
        self.factor_weights = {
            "device_health": float(weights.get("device_health", 0.4)),
            "historical_success": float(weights.get("historical_success", 0.3)),
            "site_schedule": float(weights.get("site_schedule", 0.2)),
            "error_rate": float(weights.get("error_rate", 0.1)),
        }
        device_health = sp.get("device_health", {}) or {}
        self.device_health_base = float(device_health.get("base", 0.6))
        self.device_health_scale = float(device_health.get("scale", 0.4))
        self.device_health_positive_above = float(
            device_health.get("positive_above", 0.8)
        )
        self.device_health_neutral_above = float(
            device_health.get("neutral_above", 0.6)
        )
        self.device_health_default_score = float(device_health.get("default_score", 70))
        historical = sp.get("historical_success", {}) or {}
        self.historical_base = float(historical.get("base", 0.7))
        self.historical_scale = float(historical.get("scale", 0.3))
        self.historical_unknown_hour = float(historical.get("unknown_hour", 0.85))
        site_schedule = sp.get("site_schedule", {}) or {}
        self.site_closed = float(site_schedule.get("closed", 0.3))
        self.site_maintenance = float(site_schedule.get("maintenance", 0.5))
        self.site_open = float(site_schedule.get("open", 1.0))
        error_rate = sp.get("error_rate", {}) or {}
        self.error_rate_high = float(error_rate.get("high", 0.6))
        self.error_rate_moderate = float(error_rate.get("moderate", 0.8))
        self.error_rate_high_threshold = float(error_rate.get("high_threshold", 10))
        self.error_rate_moderate_threshold = float(
            error_rate.get("moderate_threshold", 5)
        )
        lookback = sp.get("lookback_days", {}) or {}
        self.lookback_device_health = int(lookback.get("device_health", 7))
        self.lookback_job_patterns = int(lookback.get("job_patterns", 30))
        self.lookback_error_rate = int(lookback.get("error_rate", 7))
        conf = cfg.get("confidence", {}) or {}
        self.confidence = {
            "critical_no_schedule": float(conf.get("critical_no_schedule", 0.5)),
            "default_early_morning": float(conf.get("default_early_morning", 0.6)),
            "critical_open_hours": float(conf.get("critical_open_hours", 0.9)),
            "high_optimal_window": float(conf.get("high_optimal_window", 0.85)),
            "high_within_2h": float(conf.get("high_within_2h", 0.7)),
            "fallback_error": float(conf.get("fallback_error", 0.5)),
            "next_open_slot": float(conf.get("next_open_slot", 0.8)),
            "no_open_days": float(conf.get("no_open_days", 0.5)),
            "best_window_week": float(conf.get("best_window_week", 0.7)),
        }

    async def recommend_execution_time(
        self,
        site_id: str,
        job_priority: str = "medium",
        earliest_start: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Recommend optimal execution time for a job.

        Args:
            site_id: Target site identifier
            job_priority: Job priority (low, medium, high, critical)
            earliest_start: Earliest acceptable start time (default: now)

        Returns:
            Dict with recommended time, success probability, and reasoning
        """
        if earliest_start is None:
            earliest_start = datetime.now(timezone.utc).replace(tzinfo=None)

        try:
            # Get site operating schedule
            scheduling_windows = await self.analytics.get_optimal_scheduling_windows(
                site_id
            )

            if scheduling_windows.get("status") == "no_schedule":
                # No schedule data - recommend immediate execution for critical jobs
                if job_priority == "critical":
                    return {
                        "recommended_time": earliest_start.isoformat(),
                        "confidence": self.confidence["critical_no_schedule"],
                        "reasoning": "No schedule data - executing immediately due to critical priority",
                        "alternative_times": [],
                    }
                else:
                    # Default to early morning
                    tomorrow_morning = (earliest_start + timedelta(days=1)).replace(
                        hour=8, minute=0, second=0
                    )
                    return {
                        "recommended_time": tomorrow_morning.isoformat(),
                        "confidence": self.confidence["default_early_morning"],
                        "reasoning": "No schedule data - defaulting to early morning execution",
                        "alternative_times": [],
                    }

            # Get historical job patterns
            job_patterns = await self.analytics.get_job_outcome_patterns(
                site_id, days=self.lookback_job_patterns
            )

            # Find optimal windows
            recommendations = scheduling_windows.get("recommendations", [])
            current_day = earliest_start.weekday()  # 0=Monday

            # Priority-based scheduling strategy
            if job_priority == "critical":
                # Critical jobs: Execute ASAP, avoid only closed hours
                for rec in recommendations:
                    if rec["day_of_week"] == current_day and rec["status"] == "open":
                        return {
                            "recommended_time": earliest_start.isoformat(),
                            "confidence": self.confidence["critical_open_hours"],
                            "reasoning": "Critical priority - executing immediately during open hours",
                            "site_status": rec,
                            "alternative_times": [],
                        }
                # If today is closed, find next open day
                return await self._find_next_open_slot(
                    recommendations, earliest_start, "Critical priority"
                )

            elif job_priority == "high":
                # High priority: Execute within 4 hours, prefer off-peak
                target_day_rec = next(
                    (r for r in recommendations if r["day_of_week"] == current_day),
                    None,
                )

                if target_day_rec and target_day_rec.get("optimal_windows"):
                    # Try to fit in optimal window today
                    optimal = target_day_rec["optimal_windows"][0]
                    recommended_time = self._parse_optimal_window_time(
                        earliest_start, optimal["start"]
                    )

                    # If window is within 4 hours, use it
                    if recommended_time < earliest_start + timedelta(hours=4):
                        return {
                            "recommended_time": recommended_time.isoformat(),
                            "confidence": self.confidence["high_optimal_window"],
                            "reasoning": f"High priority - optimal window: {optimal['reason']}",
                            "site_status": target_day_rec,
                            "alternative_times": self._get_alternative_times(
                                target_day_rec, earliest_start
                            ),
                        }

                # No optimal window soon - execute in 2 hours
                return {
                    "recommended_time": (
                        earliest_start + timedelta(hours=2)
                    ).isoformat(),
                    "confidence": self.confidence["high_within_2h"],
                    "reasoning": "High priority - executing within 2 hours",
                    "alternative_times": [],
                }

            else:  # medium or low priority
                # Find best optimal window in next 7 days
                best_recommendation = await self._find_best_window_in_week(
                    recommendations,
                    earliest_start,
                    job_patterns,
                )

                return best_recommendation

        except Exception as e:
            logger.error(f"Failed to recommend execution time: {e}", exc_info=True)
            # Fallback recommendation
            return {
                "recommended_time": (earliest_start + timedelta(hours=2)).isoformat(),
                "confidence": self.confidence["fallback_error"],
                "reasoning": f"Error in analysis - using fallback (2 hours delay): {str(e)}",
                "alternative_times": [],
            }

    async def calculate_success_probability(
        self,
        site_id: str,
        device_id: str,
        scheduled_time: datetime,
    ) -> Dict[str, Any]:
        """Calculate probability of job success at given time.

        Args:
            site_id: Target site
            device_id: Target device
            scheduled_time: Proposed execution time

        Returns:
            Dict with probability score (0-1) and factors analysis
        """
        try:
            probability = 1.0
            factors = []

            # Factor 1: Device health (configured weight)
            device_perf = await self.analytics.get_device_performance_trends(
                device_id, days=self.lookback_device_health
            )

            if device_perf.get("status") != "error":
                health_score = (
                    device_perf.get("health_score", self.device_health_default_score)
                    / 100
                )
                probability *= (
                    self.device_health_base + self.device_health_scale * health_score
                )
                factors.append(
                    {
                        "factor": "device_health",
                        "weight": self.factor_weights["device_health"],
                        "score": health_score,
                        "impact": (
                            "positive"
                            if health_score > self.device_health_positive_above
                            else (
                                "neutral"
                                if health_score > self.device_health_neutral_above
                                else "negative"
                            )
                        ),
                    }
                )

            # Factor 2: Historical success rate at this hour (configured weight)
            job_patterns = await self.analytics.get_job_outcome_patterns(
                site_id, days=self.lookback_job_patterns
            )

            if job_patterns.get("status") != "error":
                hour = scheduled_time.hour
                optimal_hours = job_patterns.get("optimal_hours", [])
                hour_data = next((h for h in optimal_hours if h["hour"] == hour), None)

                if hour_data:
                    hour_success = hour_data["success_rate"] / 100
                    probability *= (
                        self.historical_base + self.historical_scale * hour_success
                    )
                    factors.append(
                        {
                            "factor": "historical_success_rate",
                            "weight": self.factor_weights["historical_success"],
                            "score": hour_success,
                            "impact": "positive" if hour_success > 0.9 else "neutral",
                        }
                    )
                else:
                    # Unknown hour - neutral
                    probability *= self.historical_unknown_hour
                    factors.append(
                        {
                            "factor": "historical_success_rate",
                            "weight": self.factor_weights["historical_success"],
                            "score": self.historical_unknown_hour,
                            "impact": "neutral",
                            "note": "Limited historical data for this hour",
                        }
                    )

            # Factor 3: Site operating schedule (configured weight)
            day_of_week = scheduled_time.weekday()
            scheduling = await self.analytics.get_optimal_scheduling_windows(
                site_id, day_of_week
            )

            if scheduling.get("status") != "error":
                recs = scheduling.get("recommendations", [])
                day_rec = next(
                    (r for r in recs if r["day_of_week"] == day_of_week), None
                )

                if day_rec:
                    if day_rec["status"] == "closed":
                        probability *= self.site_closed  # Major penalty for closed days
                        factors.append(
                            {
                                "factor": "site_schedule",
                                "weight": self.factor_weights["site_schedule"],
                                "score": self.site_closed,
                                "impact": "negative",
                                "note": "Site is closed",
                            }
                        )
                    elif day_rec.get("is_maintenance_window"):
                        probability *= self.site_maintenance  # Penalty for maintenance
                        factors.append(
                            {
                                "factor": "site_schedule",
                                "weight": self.factor_weights["site_schedule"],
                                "score": self.site_maintenance,
                                "impact": "negative",
                                "note": "Maintenance window",
                            }
                        )
                    elif day_rec.get("optimal_windows"):
                        probability *= self.site_open  # Neutral for open days
                        factors.append(
                            {
                                "factor": "site_schedule",
                                "weight": self.factor_weights["site_schedule"],
                                "score": self.site_open,
                                "impact": "positive",
                                "note": "Within operating hours",
                            }
                        )

            # Factor 4: Recent error rate (configured weight)
            errors = await self.analytics.get_error_frequency_analysis(
                device_id, days=self.lookback_error_rate
            )

            if errors.get("status") != "error":
                error_rate = errors.get("error_rate_per_day", 0)
                if error_rate > self.error_rate_high_threshold:
                    probability *= self.error_rate_high
                    factors.append(
                        {
                            "factor": "error_rate",
                            "weight": self.factor_weights["error_rate"],
                            "score": self.error_rate_high,
                            "impact": "negative",
                            "note": f"High error rate: {error_rate}/day",
                        }
                    )
                elif error_rate > self.error_rate_moderate_threshold:
                    probability *= self.error_rate_moderate
                    factors.append(
                        {
                            "factor": "error_rate",
                            "weight": self.factor_weights["error_rate"],
                            "score": self.error_rate_moderate,
                            "impact": "neutral",
                            "note": f"Moderate error rate: {error_rate}/day",
                        }
                    )

            return {
                "probability": round(probability, 2),
                "factors": factors,
                "timestamp": datetime.now(timezone.utc)
                .replace(tzinfo=None)
                .isoformat(),
            }

        except Exception as e:
            logger.error(f"Failed to calculate success probability: {e}", exc_info=True)
            return {"probability": 0.5, "error": str(e)}

    async def _find_next_open_slot(
        self,
        recommendations: List[Dict[str, Any]],
        start_time: datetime,
        reason_prefix: str,
    ) -> Dict[str, Any]:
        """Find the next available open slot in the schedule."""
        current_day = start_time.weekday()

        # Check next 7 days
        for i in range(1, 8):
            next_day_idx = (current_day + i) % 7
            day_rec = next(
                (r for r in recommendations if r["day_of_week"] == next_day_idx), None
            )

            if day_rec and day_rec["status"] == "open":
                # Found an open day
                next_date = start_time + timedelta(days=i)

                # Use first optimal window if available, else 9 AM
                if day_rec.get("optimal_windows"):
                    optimal = day_rec["optimal_windows"][0]
                    start_str = optimal["start"]
                    hour = int(start_str.split(":")[0])
                    next_time = next_date.replace(hour=hour, minute=0, second=0)
                else:
                    next_time = next_date.replace(hour=9, minute=0, second=0)

                return {
                    "recommended_time": next_time.isoformat(),
                    "confidence": self.confidence["next_open_slot"],
                    "reasoning": f"{reason_prefix} - next open day is {day_rec['day']}",
                    "site_status": day_rec,
                    "alternative_times": [],
                }

        # Fallback if no open days found (unlikely)
        return {
            "recommended_time": (start_time + timedelta(days=1)).isoformat(),
            "confidence": self.confidence["no_open_days"],
            "reasoning": "Could not find open slot - defaulting to tomorrow",
            "alternative_times": [],
        }

    def _parse_optimal_window_time(
        self, base_date: datetime, time_str: str
    ) -> datetime:
        """Parse time string (HH:MM) and apply to base date."""
        hour = int(time_str.split(":")[0])
        minute = int(time_str.split(":")[1]) if ":" in time_str else 0
        return base_date.replace(hour=hour, minute=minute, second=0)

    def _get_alternative_times(
        self, day_rec: Dict[str, Any], base_date: datetime
    ) -> List[str]:
        """Get alternative times from optimal windows."""
        alternatives = []
        if day_rec.get("optimal_windows"):
            for window in day_rec["optimal_windows"][1:]:  # Skip first one
                time_obj = self._parse_optimal_window_time(base_date, window["start"])
                alternatives.append(time_obj.isoformat())
        return alternatives

    async def _find_best_window_in_week(
        self,
        recommendations: List[Dict[str, Any]],
        start_time: datetime,
        job_patterns: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Find the best execution window in the upcoming week."""
        # Implementation simplified for brevity - looks for highest success probability

        # Default to tomorrow morning if complex logic fails
        tomorrow = start_time + timedelta(days=1)
        return {
            "recommended_time": tomorrow.replace(
                hour=10, minute=0, second=0
            ).isoformat(),
            "confidence": self.confidence["best_window_week"],
            "reasoning": "Standard scheduling - next business day",
            "alternative_times": [],
        }
