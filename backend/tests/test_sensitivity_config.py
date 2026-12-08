"""Tests that sensitivity checks read their numbers from config.

Server-side checks read ``anomaly_detection`` (and ``analytics``) in
``ai/config.yaml``; device-side checks read ``alert_thresholds`` in the agent
config. These tests make sure a changed config value really changes the
decision, so a value cannot silently fall back to a hardcoded number.
"""

import os
import sys

import pytest
import yaml

current_dir = os.path.dirname(os.path.abspath(__file__))
workspace_root = os.path.abspath(os.path.join(current_dir, "../../"))
if workspace_root not in sys.path:
    sys.path.insert(0, workspace_root)

from ai.anomaly_detection import DEFAULT_LEVELS, AnomalyDetector  # noqa: E402
from homepot.agent.utils import alerts, security_checks  # noqa: E402
from homepot.app.ai_ops import anomaly_scan  # noqa: E402


def _detector_with(tmp_path, section):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"anomaly_detection": section}))
    return AnomalyDetector(config_path=str(path), sensitivity=1.0)


def test_shipped_config_has_one_sensitivity_home():
    """ai/config.yaml holds thresholds, weights and levels in one section."""
    with open(os.path.join(workspace_root, "ai", "config.yaml")) as f:
        cfg = yaml.safe_load(f)
    section = cfg["anomaly_detection"]
    for key in ("sensitivity", "thresholds", "score_weights", "levels"):
        assert key in section
    assert section["thresholds"]["clock_skew_seconds"] == 300
    assert section["levels"]["critical_score"] == 0.8


def test_clock_skew_threshold_from_config(tmp_path):
    """Clock skew is flagged against thresholds.clock_skew_seconds."""
    loose = _detector_with(tmp_path, {"thresholds": {"clock_skew_seconds": 600}})
    _, reasons = loose.check_anomaly({"clock_skew_seconds": 400})
    assert not any("Clock Skew" in r for r in reasons)

    default = AnomalyDetector(config_path="non_existent.yaml", sensitivity=1.0)
    _, reasons = default.check_anomaly({"clock_skew_seconds": 400})
    assert any("Clock Skew" in r for r in reasons)


def test_pending_update_threshold_from_config(tmp_path):
    """Pending updates are flagged against thresholds.pending_update_count."""
    detector = _detector_with(tmp_path, {"thresholds": {"pending_update_count": 3}})
    _, reasons = detector.check_anomaly({"pending_update_count": 2})
    assert not any("Pending OS Updates" in r for r in reasons)
    _, reasons = detector.check_anomaly({"pending_update_count": 4})
    assert any("Pending OS Updates" in r for r in reasons)


def test_levels_default_and_override(tmp_path):
    """The levels block falls back to defaults key by key."""
    assert AnomalyDetector(config_path="non_existent.yaml").levels == DEFAULT_LEVELS
    detector = _detector_with(tmp_path, {"levels": {"critical_score": 0.9}})
    assert detector.levels["critical_score"] == 0.9
    assert detector.levels["anomaly_score_threshold"] == 0.5


def test_classify_level_uses_critical_score():
    """Level 3 starts at the configured critical score."""
    assert anomaly_scan.classify_anomaly_level(0.85) == 3
    assert anomaly_scan.classify_anomaly_level(0.85, critical_score=0.9) == 1


def test_scan_interval_reads_config(monkeypatch):
    """The scan loop sleeps for scan_interval_minutes."""
    monkeypatch.setattr(
        "ai.config.load_ai_config",
        lambda: {"anomaly_detection": {"scan_interval_minutes": 2}},
    )
    assert anomaly_scan._scan_interval_seconds() == 120


def test_scan_interval_falls_back_on_bad_value(monkeypatch):
    """A zero or invalid interval falls back to 5 minutes."""
    monkeypatch.setattr(
        "ai.config.load_ai_config",
        lambda: {"anomaly_detection": {"scan_interval_minutes": 0}},
    )
    assert anomaly_scan._scan_interval_seconds() == 300


@pytest.fixture
def restore_alert_thresholds():
    """Reset the agent thresholds after each test."""
    yield
    alerts.configure_alert_thresholds(None)


def test_agent_thresholds_drive_network_quality(restore_alert_thresholds):
    """Network quality uses the agent's alert_thresholds."""
    alerts.configure_alert_thresholds(None)
    assert security_checks._network_quality_status(11, None) == "poor"
    alerts.configure_alert_thresholds({"network_errors_poor": 20})
    assert security_checks._network_quality_status(11, None) == "fair"
    alerts.configure_alert_thresholds({"packet_loss_poor_percent": 1})
    assert security_checks._network_quality_status(None, 2.0) == "poor"


def test_agent_thresholds_ignore_non_numbers(restore_alert_thresholds):
    """Non-numeric overrides are ignored, numbers win."""
    merged = alerts.configure_alert_thresholds({"cpu": "high", "disk": 70})
    assert merged["cpu"] == 90.0
    assert merged["disk"] == 70.0


def test_agent_timeouts_from_config():
    """Agent timeouts come from the ``timeouts`` block, with safe fallbacks."""
    from homepot.agent.utils import timeouts

    try:
        assert timeouts.agent_timeout("command_seconds") == 10.0
        timeouts.configure_timeouts({"command_seconds": 25, "http_seconds": -1})
        assert timeouts.agent_timeout("command_seconds") == 25.0
        assert timeouts.agent_timeout("http_seconds") == 10.0
    finally:
        timeouts.configure_timeouts(None)


def test_shipped_agent_config_matches_defaults():
    """agent-config.json lists the same values as the code defaults."""
    import json

    from homepot.agent.utils.alerts import DEFAULT_ALERT_THRESHOLDS
    from homepot.agent.utils.timeouts import DEFAULT_TIMEOUTS

    path = os.path.join(
        workspace_root, "backend", "src", "homepot", "agent", "agent-config.json"
    )
    with open(path) as f:
        cfg = json.load(f)
    for key, value in cfg["alert_thresholds"].items():
        assert DEFAULT_ALERT_THRESHOLDS[key] == value
    assert {k: float(v) for k, v in cfg["timeouts"].items()} == DEFAULT_TIMEOUTS
