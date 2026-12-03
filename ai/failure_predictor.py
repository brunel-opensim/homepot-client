"""Failure Prediction Engine - Predict device failures before they occur.

This module analyzes patterns in metrics, errors, and state changes to
identify devices at risk of failure and generate early warnings.
"""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Dict, List, Optional

from .analytics_service import AIAnalyticsService
from .config import load_ai_config

logger = logging.getLogger(__name__)


class FailurePredictor:
    """Predicts device failures using pattern analysis."""

    def __init__(self, event_store: Any = None) -> None:
        """Initialize the failure predictor.

        Args:
            event_store: Optional event store (kept for compatibility with existing code)
        """
        self.analytics = AIAnalyticsService()
        self.event_store = event_store

        # Weights, thresholds, and risk bands come from
        # ``failure_prediction`` in ``ai/config.yaml``; the fallbacks match the
        # config defaults so a missing key cannot silently change behaviour.
        cfg = (load_ai_config() or {}).get("failure_prediction", {}) or {}
        weights = cfg.get("factor_weights", {}) or {}
        self.factor_weights = {
            "resource": float(weights.get("resource", 0.35)),
            "error": float(weights.get("error", 0.30)),
            "state": float(weights.get("state", 0.20)),
            "health": float(weights.get("health", 0.15)),
        }
        resource = cfg.get("resource_thresholds", {}) or {}
        self.resource_thresholds = {
            "cpu_percent": float(resource.get("cpu_percent", 80)),
            "memory_percent": float(resource.get("memory_percent", 85)),
        }
        self.error_rate_critical = float(cfg.get("error_rate_critical", 10))
        self.error_rate_high = float(cfg.get("error_rate_high", 5))
        self.state_unstable = float(cfg.get("state_unstable", 0.3))
        self.state_moderate = float(cfg.get("state_moderate", 0.7))
        self.health_critical = float(cfg.get("health_critical", 30))
        self.health_low = float(cfg.get("health_low", 50))
        self.health_declining = float(cfg.get("health_declining", 70))
        bands = cfg.get("risk_bands", {}) or {}
        self.risk_bands = {
            "critical": float(bands.get("critical", 0.8)),
            "high": float(bands.get("high", 0.5)),
            "medium": float(bands.get("medium", 0.2)),
        }
        self.failure_time_threshold = float(cfg.get("failure_time_threshold", 0.5))
        conf = cfg.get("confidence", {}) or {}
        self.confidence_base = float(conf.get("base", 0.5))
        self.confidence_per_factor = float(conf.get("per_factor", 0.1))
        self.confidence_max = float(conf.get("max", 0.95))

    async def predict_device_failure(
        self,
        device_id: str,
        prediction_window_hours: int = 24,
    ) -> Dict[str, Any]:
        """Predict likelihood of device failure in the next N hours.

        Args:
            device_id: Device to analyze
            prediction_window_hours: Prediction time window (default: 24h)

        Returns:
            Dict with failure probability, risk level, and contributing factors
        """
        try:
            risk_score = 0.0
            risk_factors = []

            # Factor 1: Resource trends (CPU/Memory/Disk)
            resource_risk = await self._analyze_resource_trends(device_id)
            risk_score += resource_risk["score"] * self.factor_weights["resource"]
            if resource_risk["score"] > 0:
                risk_factors.extend(resource_risk["factors"])

            # Factor 2: Error frequency and severity
            error_risk = await self._analyze_error_patterns(device_id)
            risk_score += error_risk["score"] * self.factor_weights["error"]
            if error_risk["score"] > 0:
                risk_factors.extend(error_risk["factors"])

            # Factor 3: State transition instability
            state_risk = await self._analyze_state_stability(device_id)
            risk_score += state_risk["score"] * self.factor_weights["state"]
            if state_risk["score"] > 0:
                risk_factors.extend(state_risk["factors"])

            # Factor 4: Historical health score
            health_risk = await self._analyze_health_trend(device_id)
            risk_score += health_risk["score"] * self.factor_weights["health"]
            if health_risk["score"] > 0:
                risk_factors.extend(health_risk["factors"])

            # Normalize to 0-1 range
            failure_probability = min(1.0, max(0.0, risk_score))

            # Determine risk level
            risk_level = self._determine_risk_level(failure_probability)

            # Generate recommendations
            recommendations = self._generate_recommendations(risk_level, risk_factors)

            return {
                "device_id": device_id,
                "failure_probability": round(failure_probability, 3),
                "risk_level": risk_level,
                "prediction_window_hours": prediction_window_hours,
                "confidence": self._calculate_confidence(risk_factors),
                "risk_factors": sorted(
                    risk_factors, key=lambda x: x.get("severity", 0), reverse=True
                ),
                "recommendations": recommendations,
                "prediction_timestamp": datetime.now(timezone.utc)
                .replace(tzinfo=None)
                .isoformat(),
                "predicted_failure_time": (
                    self._estimate_failure_time(
                        failure_probability, prediction_window_hours
                    )
                    if failure_probability > self.failure_time_threshold
                    else None
                ),
            }
        except Exception as e:
            logger.error(f"Failed to predict failure: {e}", exc_info=True)
            return {
                "device_id": device_id,
                "error": "Failed to generate failure prediction due to an internal error.",
                "failure_probability": 0.0,
                "risk_level": "unknown",
            }

    async def _analyze_resource_trends(self, device_id: str) -> Dict[str, Any]:
        """Analyze resource usage trends."""
        try:
            trends = await self.analytics.get_device_performance_trends(
                device_id, days=3
            )
            if trends.get("status") == "error":
                return {"score": 0.0, "factors": []}

            metrics = trends.get("metrics", {})
            score = 0.0
            factors = []

            if (
                metrics.get("avg_cpu_percent", 0)
                > self.resource_thresholds["cpu_percent"]
            ):
                score += 0.5
                factors.append(
                    {"type": "resource", "name": "High CPU Usage", "severity": 0.8}
                )

            if (
                metrics.get("avg_memory_percent", 0)
                > self.resource_thresholds["memory_percent"]
            ):
                score += 0.5
                factors.append(
                    {"type": "resource", "name": "High Memory Usage", "severity": 0.9}
                )

            return {"score": min(1.0, score), "factors": factors}
        except Exception:
            return {"score": 0.0, "factors": []}

    async def _analyze_error_patterns(self, device_id: str) -> Dict[str, Any]:
        """Analyze error logs."""
        try:
            errors = await self.analytics.get_error_frequency_analysis(
                device_id, days=3
            )
            if errors.get("status") == "error":
                return {"score": 0.0, "factors": []}

            rate = errors.get("error_rate_per_day", 0)
            score = 0.0
            factors = []

            if rate > self.error_rate_critical:
                score = 1.0
                factors.append(
                    {"type": "error", "name": "Critical Error Rate", "severity": 1.0}
                )
            elif rate > self.error_rate_high:
                score = 0.6
                factors.append(
                    {"type": "error", "name": "High Error Rate", "severity": 0.6}
                )

            return {"score": score, "factors": factors}
        except Exception:
            return {"score": 0.0, "factors": []}

    async def _analyze_state_stability(self, device_id: str) -> Dict[str, Any]:
        """Analyze state transition stability using the analytics service.

        Uses get_state_stability_analysis to get a stability score. High
        flapping (state transitions) indicates an unstable device.
        """
        try:
            stability = await self.analytics.get_state_stability_analysis(device_id)
            if (
                stability.get("status") == "no_data"
                or stability.get("status") == "error"
            ):
                return {"score": 0.0, "factors": []}

            stability_score = stability.get("stability_score", 1.0)
            score = 0.0
            factors = []
            if stability_score < self.state_unstable:
                score = 1.0
                factors.append(
                    {
                        "type": "state",
                        "name": "High State Instability",
                        "severity": 1.0,
                    }
                )
            elif stability_score < self.state_moderate:
                score = 0.5
                factors.append(
                    {
                        "type": "state",
                        "name": "Moderate State Instability",
                        "severity": 0.5,
                    }
                )

            return {"score": score, "factors": factors}
        except Exception:
            return {"score": 0.0, "factors": []}

    async def _analyze_health_trend(self, device_id: str) -> Dict[str, Any]:
        """Analyze health score trend over recent metrics.

        Uses the analytics service to get an average health score. A low or
        declining health score indicates elevated failure risk.
        """
        try:
            health = await self.analytics.get_health_score_history(device_id)
            if health.get("status") == "no_data" or health.get("status") == "error":
                return {"score": 0.0, "factors": []}

            avg_health = health.get("avg_health_score", 100)
            score = 0.0
            factors = []

            if avg_health < self.health_critical:
                score = 1.0
                factors.append(
                    {"type": "health", "name": "Critical Health Score", "severity": 1.0}
                )
            elif avg_health < self.health_low:
                score = 0.6
                factors.append(
                    {"type": "health", "name": "Low Health Score", "severity": 0.6}
                )
            elif avg_health < self.health_declining:
                score = 0.3
                factors.append(
                    {
                        "type": "health",
                        "name": "Declining Health Score",
                        "severity": 0.3,
                    }
                )

            return {"score": score, "factors": factors}
        except Exception:
            return {"score": 0.0, "factors": []}

    def _determine_risk_level(self, probability: float) -> str:
        if probability > self.risk_bands["critical"]:
            return "critical"
        elif probability > self.risk_bands["high"]:
            return "high"
        elif probability > self.risk_bands["medium"]:
            return "medium"
        return "low"

    def _generate_recommendations(
        self, risk_level: str, factors: List[Dict]
    ) -> List[str]:
        recs = []
        if risk_level == "critical":
            recs.append("Immediate maintenance required")
        elif risk_level == "high":
            recs.append("Schedule inspection within 24 hours")

        for factor in factors:
            if factor["name"] == "High CPU Usage":
                recs.append("Check for runaway processes")
            elif factor["name"] == "High Memory Usage":
                recs.append("Check for memory leaks")

        return recs

    def _calculate_confidence(self, factors: List[Dict]) -> float:
        # Simple confidence based on number of factors found
        if not factors:
            return self.confidence_base
        return min(
            self.confidence_max,
            self.confidence_base + (len(factors) * self.confidence_per_factor),
        )

    def _estimate_failure_time(self, probability: float, window: int) -> str:
        # Rough estimate
        hours = window * (1.0 - probability)
        return (
            datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=hours)
        ).isoformat()

    async def identify_at_risk_devices(
        self,
        site_id: Optional[str] = None,
        min_risk_level: str = "medium",
    ) -> Dict[str, Any]:
        """Identify all devices currently at risk of failure.

        Args:
            site_id: Optional site filter
            min_risk_level: Minimum risk level to include

        Returns:
            Dict containing list of at-risk devices
        """
        # TODO: Implement actual identification logic
        return {
            "site_id": site_id,
            "min_risk_level": min_risk_level,
            "at_risk_count": 0,
            "devices": [],
            "generated_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }
