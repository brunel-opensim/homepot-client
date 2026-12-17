"""Anomaly level rules shared by the scheduled scan and the UQ studies.

The scheduled scan (``homepot.app.ai_ops.anomaly_scan``) turns a detector score
into a 0-3 level. That module needs the database, so the pure parts live here:
the level rule, the critical-security rule, and the list of ``extra_metrics``
keys the scan hands to the detector. ``uq/study9_security_posture`` imports
these directly, so the study always runs the same rules as the live scan.
"""

from typing import Any, Dict

#: Config fallback for ``anomaly_detection.persistent_breach_count``.
DEFAULT_PERSISTENT_BREACH_COUNT = 3

#: Config fallback for ``anomaly_detection.levels.critical_score``.
DEFAULT_CRITICAL_SCORE = 0.8

#: ``DeviceMetrics.extra_metrics`` keys the scheduled scan passes to
#: ``AnomalyDetector.check_anomaly``. A key that is stored but not listed here
#: is never scored by the scan.
SCAN_EXTRA_METRIC_KEYS = (
    "battery_percent",
    "battery_charging",
    "battery_soh_percent",
    "battery_cycle_count",
    "cpu_temp_c",
    "system_temp_c",
    "gpu_temp_c",
    "cpu_speed_mhz",
    "cpu_speed_max_mhz",
    "wifi_signal_dbm",
    "wifi_link_rate_mbps",
    "network_download_bytes_s",
    "network_upload_bytes_s",
    "active_connections",
    "av_status",
    "av_real_time_protection",
    "av_definitions_age_days",
    "active_threat_count",
    "firewall_status",
    "agent_file_integrity",
    "os_security_update_age_days",
)


def _is_positive_number(value: Any) -> bool:
    """Return True for a positive numeric value, excluding booleans."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def is_critical_security_finding(metrics: Dict[str, Any]) -> bool:
    """Return True for an active threat or an agent file-integrity mismatch.

    These force Level 3 whatever the score (PR #1142).
    """
    integrity = metrics.get("agent_file_integrity")
    return _is_positive_number(metrics.get("active_threat_count")) or (
        isinstance(integrity, str) and integrity.lower() == "mismatch"
    )


def classify_anomaly_level(
    score: float,
    *,
    consecutive_failures: float = 0.0,
    flapping_count: float = 0.0,
    consecutive_failure_threshold: float = 3.0,
    flapping_threshold: float = 5.0,
    breach_count: int = 0,
    persistent_breach_count: int = DEFAULT_PERSISTENT_BREACH_COUNT,
    critical_security_finding: bool = False,
    critical_score: float = DEFAULT_CRITICAL_SCORE,
) -> int:
    """Map a scan score plus persistence signals onto a 0-3 anomaly level.

    * 0 — normal (no breach).
    * 1 — transient (a single low-impact breach).
    * 2 — persistent (repeated breaches, consecutive failures, or flapping).
    * 3 — critical (score >= ``critical_score``, default 0.8, or a critical
      security finding).

    Active threats and agent file-integrity mismatches pass
    ``critical_security_finding=True``. They force Level 3 regardless of the
    sensitivity-scaled score, so 0.6 x 0.8 = 0.48 cannot down-rank them.
    """
    if critical_security_finding:
        return 3
    if score <= 0:
        return 0
    if score >= critical_score:
        return 3
    if consecutive_failures >= consecutive_failure_threshold:
        return 2
    if flapping_count > flapping_threshold:
        return 2
    if breach_count >= persistent_breach_count:
        return 2
    return 1
