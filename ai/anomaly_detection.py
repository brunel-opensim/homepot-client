"""Module for detecting anomalies in device metrics."""

import logging
from typing import Any, Dict

from .config import load_ai_config

logger = logging.getLogger(__name__)

# Fallback defaults used when ai/config.yaml does not supply a value (see
# ai/config.py). Runtime thresholds come from the anomaly_detection section.
DEFAULT_SENSITIVITY = 0.8
DEFAULT_CPU_PERCENT = 90.0
DEFAULT_MEMORY_PERCENT = 90.0
DEFAULT_DISK_PERCENT = 90.0
DEFAULT_ERROR_RATE = 0.05
DEFAULT_NETWORK_LATENCY_MS = 200.0
DEFAULT_MAX_FLAPPING_COUNT = 5
DEFAULT_CONSECUTIVE_FAILURES = 3
DEFAULT_BATTERY_LOW_PERCENT = 20.0
DEFAULT_BATTERY_SOH_PERCENT = 80.0
DEFAULT_BATTERY_CYCLE_COUNT = 500
DEFAULT_CPU_TEMP_C = 85.0
DEFAULT_CPU_THROTTLE_RATIO = 0.5
DEFAULT_WIFI_SIGNAL_DBM = -80.0
DEFAULT_AV_DEFINITIONS_MAX_AGE_DAYS = 30
DEFAULT_OS_SECURITY_UPDATE_MAX_AGE_DAYS = 30
DEFAULT_CLOCK_SKEW_SECONDS = 300
DEFAULT_PENDING_UPDATE_COUNT = 0

# Score -> level mapping used when ``anomaly_detection.levels`` is absent.
DEFAULT_LEVELS: Dict[str, Any] = {
    "critical_score": 0.8,
    "anomaly_score_threshold": 0.5,
    "offline_after_failures": 3,
}

# Per-signal score contributions used when ``anomaly_detection.score_weights``
# is absent from ``ai/config.yaml``. The keys mirror the config section and are
# read in :meth:`AnomalyDetector.__init__`.
DEFAULT_SCORE_WEIGHTS: Dict[str, float] = {
    "flapping": 0.6,
    "consecutive_failures": 0.8,
    "connectivity_offline": 0.4,
    "no_telemetry": 0.3,
    "stale_telemetry": 0.3,
    "error_rate": 0.5,
    "network_latency_ms": 0.4,
    "cpu_percent": 0.2,
    "memory_percent": 0.2,
    "disk_percent": 0.2,
    "battery_low_percent": 0.3,
    "battery_soh_percent": 0.3,
    "battery_cycle_count": 0.2,
    "cpu_temp_c": 0.3,
    "cpu_throttle_ratio": 0.2,
    "wifi_signal_dbm": 0.2,
    "av_disabled": 0.4,
    "av_none": 0.2,
    "real_time_protection_off": 0.4,
    "firewall_disabled": 0.3,
    "agent_file_integrity_mismatch": 0.6,
    "disk_encryption_disabled": 0.5,
    "disk_encryption_partial": 0.3,
    "secure_boot_disabled": 0.2,
    "pending_reboot": 0.3,
    "pending_updates": 0.2,
    "app_service_stopped": 0.4,
    "clock_skew": 0.3,
    "network_quality_poor": 0.3,
    "smart_disk_warning": 0.3,
    "smart_disk_failing": 0.6,
    "thermal_throttling": 0.3,
    "stale_definitions": 0.3,
    "stale_os_updates": 0.2,
    "active_threats": 0.6,
}


class AnomalyDetector:
    """Detects anomalies in device metrics using rule-based thresholds."""

    def __init__(
        self, config_path: str | None = None, sensitivity: float | None = None
    ) -> None:
        """Initialize the AnomalyDetector with configuration."""
        self.config = (
            load_ai_config() if config_path is None else self._load_config(config_path)
        )
        section = self.config.get("anomaly_detection", {}) or {}

        configured_sensitivity = section.get("sensitivity", DEFAULT_SENSITIVITY)
        # An explicit `sensitivity` argument overrides the configured value so
        # callers/tests can isolate the raw per-signal scoring.
        self.sensitivity = (
            sensitivity if sensitivity is not None else configured_sensitivity
        )

        thresholds = section.get("thresholds", {}) or {}
        self.thresholds = {
            "cpu_percent": thresholds.get("cpu_percent", DEFAULT_CPU_PERCENT),
            "memory_percent": thresholds.get("memory_percent", DEFAULT_MEMORY_PERCENT),
            "disk_percent": thresholds.get("disk_percent", DEFAULT_DISK_PERCENT),
            "error_rate": thresholds.get("error_rate", DEFAULT_ERROR_RATE),
            "network_latency_ms": thresholds.get(
                "network_latency_ms", DEFAULT_NETWORK_LATENCY_MS
            ),
            "flapping_count": thresholds.get(
                "max_flapping_count", DEFAULT_MAX_FLAPPING_COUNT
            ),
            "consecutive_failures": thresholds.get(
                "consecutive_failures", DEFAULT_CONSECUTIVE_FAILURES
            ),
            "battery_low_percent": thresholds.get(
                "battery_low_percent", DEFAULT_BATTERY_LOW_PERCENT
            ),
            "battery_soh_percent": thresholds.get(
                "battery_soh_percent", DEFAULT_BATTERY_SOH_PERCENT
            ),
            "battery_cycle_count": thresholds.get(
                "battery_cycle_count", DEFAULT_BATTERY_CYCLE_COUNT
            ),
            "cpu_temp_c": thresholds.get("cpu_temp_c", DEFAULT_CPU_TEMP_C),
            "cpu_throttle_ratio": thresholds.get(
                "cpu_throttle_ratio", DEFAULT_CPU_THROTTLE_RATIO
            ),
            "wifi_signal_dbm": thresholds.get(
                "wifi_signal_dbm", DEFAULT_WIFI_SIGNAL_DBM
            ),
            "av_definitions_max_age_days": thresholds.get(
                "av_definitions_max_age_days", DEFAULT_AV_DEFINITIONS_MAX_AGE_DAYS
            ),
            "os_security_update_max_age_days": thresholds.get(
                "os_security_update_max_age_days",
                DEFAULT_OS_SECURITY_UPDATE_MAX_AGE_DAYS,
            ),
            "clock_skew_seconds": thresholds.get(
                "clock_skew_seconds", DEFAULT_CLOCK_SKEW_SECONDS
            ),
            "pending_update_count": thresholds.get(
                "pending_update_count", DEFAULT_PENDING_UPDATE_COUNT
            ),
        }

        # Per-signal score contributions, configurable via
        # ``anomaly_detection.score_weights`` with these defaults as fallback.
        weights_cfg = section.get("score_weights", {}) or {}
        self.score_weights: Dict[str, float] = {
            **DEFAULT_SCORE_WEIGHTS,
            **weights_cfg,
        }

        # Score -> level mapping, configurable via ``anomaly_detection.levels``.
        levels_cfg = section.get("levels", {}) or {}
        self.levels: Dict[str, Any] = {**DEFAULT_LEVELS, **levels_cfg}
        self._warn_unreachable_levels()

    def _warn_unreachable_levels(self) -> None:
        """Warn when a level cut-off is above the highest possible score.

        The final score is ``min(raw * sensitivity, 1.0)`` with ``raw <= 1.0``,
        so it can never exceed ``min(sensitivity, 1.0)``. A cut-off above that
        silently switches the score-based path off.
        """
        try:
            max_score = min(float(self.sensitivity), 1.0)
            critical = float(self.levels["critical_score"])
            cutoff = float(self.levels["anomaly_score_threshold"])
        except (TypeError, ValueError, KeyError):
            return
        if critical > max_score:
            logger.warning(
                "anomaly_detection.levels.critical_score=%s is above the maximum "
                "possible score %s (sensitivity); score-based Level 3 can never fire",
                critical,
                max_score,
            )
        if cutoff >= max_score:
            logger.warning(
                "anomaly_detection.levels.anomaly_score_threshold=%s is at or above "
                "the maximum possible score %s (sensitivity); is_anomaly can never "
                "be true",
                cutoff,
                max_score,
            )

    @staticmethod
    def _load_config(config_path: str) -> Dict[str, Any]:
        """Load an explicit config file, degrading to ``{}`` on error."""
        try:
            import yaml

            with open(config_path, "r") as f:
                return yaml.safe_load(f) or {}
        except (OSError, yaml.YAMLError):
            return {}

    def check_anomaly(self, metrics: Dict[str, Any]) -> tuple[float, list[str]]:
        """Calculate anomaly score (0.0 to 1.0) based on metrics.

        Args:
            metrics: Dictionary containing device metrics.
                     Expected keys: cpu_percent, memory_percent, disk_percent,
                     error_rate, network_latency_ms, flapping_count, consecutive_failures,
                     battery_percent, battery_charging, battery_soh_percent,
                     battery_cycle_count, cpu_temp_c, system_temp_c,
                     cpu_speed_mhz, cpu_speed_max_mhz, wifi_signal_dbm,
                     av_status, av_real_time_protection,
                     av_definitions_age_days, active_threat_count,
                     firewall_status, agent_file_integrity,
                     os_security_update_age_days
                     Optional keys: connectivity_offline, no_telemetry, stale_telemetry

        Returns:
            tuple: (Anomaly score, List of anomaly descriptions)
        """
        score = 0.0
        anomalies = []

        try:
            # 1. Critical Stability Checks (High Impact)

            # Check Flapping (State Changes) — uses the pre-computed count of
            # healthy<->unhealthy transitions in recent health checks.
            flapping = metrics.get("flapping_count")
            if flapping is not None and flapping > self.thresholds["flapping_count"]:
                score += self.score_weights["flapping"]  # High impact
                anomalies.append(f"High Instability: {flapping} state changes/hr")

            # Check Consecutive Failures
            failures = metrics.get("consecutive_failures")
            if (
                failures is not None
                and failures >= self.thresholds["consecutive_failures"]
            ):
                score += self.score_weights["consecutive_failures"]  # Very High impact
                anomalies.append(
                    f"System Failure: {failures} consecutive health check failures"
                )

            # Connectivity: an active device with no recent heartbeat is offline.
            if metrics.get("connectivity_offline"):
                score += self.score_weights["connectivity_offline"]
                anomalies.append("Device offline (no recent heartbeat)")

            # Telemetry freshness: missing or stale metrics indicate the device
            # is not reporting, which is itself an anomaly.
            if metrics.get("no_telemetry"):
                score += self.score_weights["no_telemetry"]
                anomalies.append("No telemetry available")
            elif metrics.get("stale_telemetry"):
                score += self.score_weights["stale_telemetry"]
                anomalies.append("Stale telemetry (no recent metrics)")

            # Check Error Rate
            err = metrics.get("error_rate")
            if err is not None and err > self.thresholds["error_rate"]:
                score += self.score_weights["error_rate"]
                anomalies.append(f"High Error Rate: {err:.1%}")

            # Check Latency
            lat = metrics.get("network_latency_ms")
            if lat is not None and lat > self.thresholds["network_latency_ms"]:
                score += self.score_weights["network_latency_ms"]
                anomalies.append(f"High Latency: {lat}ms")

            # 2. Resource Usage Checks (Lower Impact - Warning Signs)

            # Check CPU
            cpu = metrics.get("cpu_percent")
            if cpu is not None and cpu > self.thresholds["cpu_percent"]:
                score += self.score_weights["cpu_percent"]
                anomalies.append(f"High CPU: {cpu}%")

            # Check Memory
            mem = metrics.get("memory_percent")
            if mem is not None and mem > self.thresholds["memory_percent"]:
                score += self.score_weights["memory_percent"]
                anomalies.append(f"High Memory: {mem}%")

            # Check Disk
            disk = metrics.get("disk_percent")
            if disk is not None and disk > self.thresholds["disk_percent"]:
                score += self.score_weights["disk_percent"]
                anomalies.append(f"High Disk Usage: {disk}%")

            # 3. Device Health Checks (new device-health signals)

            # Low battery (mobile/tablet POS about to lose power)
            battery = metrics.get("battery_percent")
            if (
                battery is not None
                and battery <= self.thresholds["battery_low_percent"]
            ):
                score += self.score_weights["battery_low_percent"]
                charging = " (charging)" if metrics.get("battery_charging") else ""
                anomalies.append(f"Low Battery: {battery}%{charging}")

            # Battery health: degraded state-of-health (permanent capacity loss).
            # Below the SOH threshold the cell is conventionally due for
            # replacement even though it still "charges to 100%".
            battery_soh = metrics.get("battery_soh_percent")
            if (
                battery_soh is not None
                and battery_soh <= self.thresholds["battery_soh_percent"]
            ):
                score += self.score_weights["battery_soh_percent"]
                anomalies.append(f"Battery Degraded: {battery_soh}% state-of-health")

            # Battery health: high cycle count (age/wear predictor).
            battery_cycles = metrics.get("battery_cycle_count")
            if (
                battery_cycles is not None
                and battery_cycles > self.thresholds["battery_cycle_count"]
            ):
                score += self.score_weights["battery_cycle_count"]
                anomalies.append(f"High Battery Cycle Count: {battery_cycles} cycles")

            # High temperature (thermal throttling / failure risk)
            cpu_temp = metrics.get("cpu_temp_c")
            sys_temp = metrics.get("system_temp_c")
            if cpu_temp is not None and cpu_temp > self.thresholds["cpu_temp_c"]:
                score += self.score_weights["cpu_temp_c"]
                anomalies.append(f"High Temperature: {cpu_temp}C")
            elif sys_temp is not None and sys_temp > self.thresholds["cpu_temp_c"]:
                score += self.score_weights["cpu_temp_c"]
                anomalies.append(f"High System Temperature: {sys_temp}C")

            # CPU throttling (current clock well below nominal maximum)
            cpu_speed = metrics.get("cpu_speed_mhz")
            cpu_max = metrics.get("cpu_speed_max_mhz")
            if (
                cpu_speed is not None
                and cpu_max is not None
                and cpu_max > 0
                and (cpu_speed / cpu_max) < self.thresholds["cpu_throttle_ratio"]
            ):
                score += self.score_weights["cpu_throttle_ratio"]
                anomalies.append(f"CPU Throttled: {cpu_speed}MHz vs {cpu_max}MHz max")

            # Weak Wi-Fi signal (link degradation)
            wifi_signal = metrics.get("wifi_signal_dbm")
            if (
                wifi_signal is not None
                and wifi_signal < self.thresholds["wifi_signal_dbm"]
            ):
                score += self.score_weights["wifi_signal_dbm"]
                anomalies.append(f"Weak Wi-Fi Signal: {wifi_signal}dBm")

            # Security posture: individual signals, never a composite score.
            av_status = metrics.get("av_status")
            if isinstance(av_status, str):
                av_status = av_status.lower()
            if av_status == "no":
                score += self.score_weights["av_disabled"]
                anomalies.append("Antivirus Disabled")
            elif av_status == "none":
                score += self.score_weights["av_none"]
                anomalies.append("No Antivirus Installed")

            real_time = metrics.get("av_real_time_protection")
            if isinstance(real_time, str):
                real_time = real_time.lower()
            if real_time == "no":
                score += self.score_weights["real_time_protection_off"]
                anomalies.append("Real-Time Protection Disabled")

            firewall = metrics.get("firewall_status")
            if isinstance(firewall, str):
                firewall = firewall.lower()
            if firewall == "no":
                score += self.score_weights["firewall_disabled"]
                anomalies.append("Firewall Disabled")

            encryption = metrics.get("disk_encryption_status")
            if isinstance(encryption, str):
                encryption = encryption.lower()
            if encryption == "no":
                score += self.score_weights["disk_encryption_disabled"]
                anomalies.append("Disk Encryption Disabled")
            elif encryption == "partial":
                score += self.score_weights["disk_encryption_partial"]
                anomalies.append("Disk Encryption Partial")

            secure_boot = metrics.get("secure_boot_status")
            if isinstance(secure_boot, str):
                secure_boot = secure_boot.lower()
            if secure_boot == "no":
                score += self.score_weights["secure_boot_disabled"]
                anomalies.append("Secure Boot Disabled")

            reboot = metrics.get("pending_reboot")
            if isinstance(reboot, str):
                reboot = reboot.lower()
            if reboot == "yes":
                score += self.score_weights["pending_reboot"]
                anomalies.append("Pending Reboot Required")

            pending_updates = metrics.get("pending_update_count")
            if isinstance(pending_updates, int) and not isinstance(
                pending_updates, bool
            ):
                if pending_updates > self.thresholds["pending_update_count"]:
                    score += self.score_weights["pending_updates"]
                    anomalies.append(f"Pending OS Updates: {pending_updates}")

            app_service = metrics.get("app_service_status")
            if isinstance(app_service, str):
                app_service = app_service.lower()
            if app_service == "stopped":
                score += self.score_weights["app_service_stopped"]
                anomalies.append("Monitored Service Stopped")

            clock_skew = metrics.get("clock_skew_seconds")
            if isinstance(clock_skew, int) and not isinstance(clock_skew, bool):
                if abs(clock_skew) > self.thresholds["clock_skew_seconds"]:
                    score += self.score_weights["clock_skew"]
                    anomalies.append(f"Clock Skew: {clock_skew}s")

            network_quality = metrics.get("network_quality_status")
            if isinstance(network_quality, str) and network_quality.lower() == "poor":
                score += self.score_weights["network_quality_poor"]
                anomalies.append("Poor Network Quality")

            smart_disk = metrics.get("smart_disk_status")
            if isinstance(smart_disk, str):
                smart_disk = smart_disk.lower()
            if smart_disk == "warning":
                score += self.score_weights["smart_disk_warning"]
                anomalies.append("Disk Health Warning")
            elif smart_disk == "failing":
                score += self.score_weights["smart_disk_failing"]
                anomalies.append("Disk Health Failing")

            thermal = metrics.get("thermal_throttling")
            if isinstance(thermal, str):
                thermal = thermal.lower()
            if thermal == "yes":
                score += self.score_weights["thermal_throttling"]
                anomalies.append("Thermal Throttling Active")

            integrity = metrics.get("agent_file_integrity")
            if isinstance(integrity, str):
                integrity = integrity.lower()
            if integrity == "mismatch":
                score += self.score_weights["agent_file_integrity_mismatch"]
                anomalies.append("Agent File Integrity Mismatch")

            definitions_age = metrics.get("av_definitions_age_days")
            if (
                isinstance(definitions_age, (int, float))
                and not isinstance(definitions_age, bool)
                and definitions_age > self.thresholds["av_definitions_max_age_days"]
            ):
                score += self.score_weights["stale_definitions"]
                anomalies.append(
                    f"Stale Virus Definitions: {int(definitions_age)} days"
                )

            os_update_age = metrics.get("os_security_update_age_days")
            if (
                isinstance(os_update_age, (int, float))
                and not isinstance(os_update_age, bool)
                and os_update_age > self.thresholds["os_security_update_max_age_days"]
            ):
                score += self.score_weights["stale_os_updates"]
                anomalies.append(
                    f"Stale OS Security Updates: {int(os_update_age)} days"
                )

            threat_count = metrics.get("active_threat_count")
            if (
                isinstance(threat_count, (int, float))
                and not isinstance(threat_count, bool)
                and threat_count > 0
            ):
                score += self.score_weights["active_threats"]
                anomalies.append(f"Active Threats Detected: {int(threat_count)}")

            # Cap score at 1.0 and scale by sensitivity. A lower sensitivity
            # reports a smaller anomaly score (more conservative), so a
            # technician can tune how strongly the detector signals anomalies.
            raw_score = min(score, 1.0)
            final_score = min(raw_score * self.sensitivity, 1.0)

            if final_score > 0:
                logger.info(
                    f"Anomaly detected (score={final_score:.2f}): {', '.join(anomalies)}"
                )

            return final_score, anomalies

        except Exception as e:
            logger.error(f"Error checking anomalies: {e}")
            return 0.0, []
