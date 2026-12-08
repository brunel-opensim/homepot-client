"""Tests that sensitivity checks read their numbers from config.

Server-side checks read ``ai/config.yaml`` (``anomaly_detection``,
``analytics``, ``job_scheduler``, ``agent``); device-side checks read
``alert_thresholds`` in the agent config. These tests make sure a changed
config value really changes the decision, and that the code fallbacks match
the shipped files, so a value cannot silently fall back to a different number.
"""

import json
import logging
import os
import sys
from types import SimpleNamespace

import pytest
import yaml

current_dir = os.path.dirname(os.path.abspath(__file__))
workspace_root = os.path.abspath(os.path.join(current_dir, "../../"))
if workspace_root not in sys.path:
    sys.path.insert(0, workspace_root)

from ai import anomaly_detection as ad  # noqa: E402
from ai.anomaly_detection import DEFAULT_LEVELS, AnomalyDetector  # noqa: E402
from homepot.agent.utils import alerts, security_checks  # noqa: E402
from homepot.app.ai_ops import anomaly_scan, autonomy, policy  # noqa: E402

AGENT_CONFIG_PATH = os.path.join(
    workspace_root, "backend", "src", "homepot", "agent", "agent-config.json"
)


def _shipped_ai_config():
    with open(os.path.join(workspace_root, "ai", "config.yaml")) as f:
        return yaml.safe_load(f)


def _detector_with(tmp_path, section, sensitivity=1.0):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"anomaly_detection": section}))
    return AnomalyDetector(config_path=str(path), sensitivity=sensitivity)


def _patch_ai_config(monkeypatch, cfg):
    monkeypatch.setattr("ai.config.load_ai_config", lambda: cfg)


# ---------------------------------------------------------------------------
# ai/config.yaml: shipped values match the code fallbacks
# ---------------------------------------------------------------------------


def test_shipped_anomaly_section_matches_code_defaults():
    """Every anomaly fallback in code equals the value shipped in the YAML."""
    section = _shipped_ai_config()["anomaly_detection"]
    for key in ("sensitivity", "thresholds", "score_weights", "levels"):
        assert key in section
    assert section["levels"] == DEFAULT_LEVELS
    thresholds = section["thresholds"]
    assert thresholds["clock_skew_seconds"] == ad.DEFAULT_CLOCK_SKEW_SECONDS
    assert thresholds["pending_update_count"] == ad.DEFAULT_PENDING_UPDATE_COUNT
    assert section["sensitivity"] == ad.DEFAULT_SENSITIVITY
    assert (
        section["scan_interval_minutes"] == anomaly_scan.DEFAULT_SCAN_INTERVAL_MINUTES
    )


def test_shipped_ai_safety_values_match_code_defaults():
    """Autonomy gates and blast radius in the YAML equal the code fallbacks."""
    agent_cfg = _shipped_ai_config()["agent"]
    gates = agent_cfg["autonomy"]
    assert gates["level_2_min_samples"] == autonomy.MIN_SAMPLES_FOR_LEVEL_2
    assert gates["level_2_min_success_rate"] == autonomy.MIN_SUCCESS_RATE_FOR_LEVEL_2
    assert gates["level_3_min_samples"] == autonomy.MIN_SAMPLES_FOR_LEVEL_3
    assert gates["level_3_min_success_rate"] == autonomy.MIN_SUCCESS_RATE_FOR_LEVEL_3
    assert agent_cfg["max_devices_per_plan"] == policy.MAX_DEVICES_PER_PLAN


# ---------------------------------------------------------------------------
# anomaly_detection: thresholds and levels
# ---------------------------------------------------------------------------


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
    detector = _detector_with(tmp_path, {"levels": {"critical_score": 0.7}})
    assert detector.levels["critical_score"] == 0.7
    assert (
        detector.levels["anomaly_score_threshold"]
        == DEFAULT_LEVELS["anomaly_score_threshold"]
    )


def test_unreachable_level_cutoffs_log_a_warning(tmp_path, caplog):
    """Cut-offs above the maximum score (= sensitivity) are reported."""
    with caplog.at_level(logging.WARNING, logger="ai.anomaly_detection"):
        _detector_with(
            tmp_path,
            {"levels": {"critical_score": 0.9, "anomaly_score_threshold": 0.8}},
            sensitivity=0.8,
        )
    assert "critical_score=0.9" in caplog.text
    assert "anomaly_score_threshold=0.8" in caplog.text


def test_reachable_level_cutoffs_do_not_warn(tmp_path, caplog):
    """The shipped cut-offs (0.8 / 0.5 with sensitivity 0.8) are reachable."""
    with caplog.at_level(logging.WARNING, logger="ai.anomaly_detection"):
        _detector_with(tmp_path, {"levels": dict(DEFAULT_LEVELS)}, sensitivity=0.8)
    assert "maximum possible score" not in caplog.text


def test_classify_level_uses_critical_score():
    """Level 3 starts at the configured critical score."""
    assert anomaly_scan.classify_anomaly_level(0.85) == 3
    assert anomaly_scan.classify_anomaly_level(0.85, critical_score=0.9) == 1


def test_critical_findings_are_not_configurable():
    """PR #1142: active threats / integrity mismatches are always Level 3."""
    assert not any(key.startswith("critical_on") for key in DEFAULT_LEVELS)
    levels = _shipped_ai_config()["anomaly_detection"]["levels"]
    assert not any(key.startswith("critical_on") for key in levels)
    # A high critical_score cannot down-rank a critical security finding.
    level = anomaly_scan.classify_anomaly_level(
        0.48, critical_score=0.99, critical_security_finding=True
    )
    assert level == 3


def test_scan_interval_reads_config(monkeypatch):
    """The scan loop sleeps for scan_interval_minutes."""
    _patch_ai_config(monkeypatch, {"anomaly_detection": {"scan_interval_minutes": 2}})
    assert anomaly_scan._scan_interval_seconds() == 120


def test_scan_interval_falls_back_on_bad_value(monkeypatch):
    """A zero or invalid interval falls back to the default."""
    _patch_ai_config(monkeypatch, {"anomaly_detection": {"scan_interval_minutes": 0}})
    expected = anomaly_scan.DEFAULT_SCAN_INTERVAL_MINUTES * 60
    assert anomaly_scan._scan_interval_seconds() == expected


# ---------------------------------------------------------------------------
# analytics, job scheduler, autonomy, plan policy
# ---------------------------------------------------------------------------


def test_analytics_section_is_read(monkeypatch):
    """The analytics helper returns the configured section."""
    from ai import analytics_service

    _patch_ai_config(monkeypatch, {"analytics": {"critical_cpu_percent": 70}})
    assert analytics_service._analytics_config()["critical_cpu_percent"] == 70

    shipped = _shipped_ai_config()["analytics"]
    assert shipped["critical_cpu_percent"] == 80
    assert shipped["critical_error_rate"] == 0.1
    assert shipped["health_score_penalty_caps"] == {"cpu": 30, "memory": 30, "disk": 20}
    assert shipped["optimal_hours"] == {"min_jobs": 5, "min_success_percent": 90}


def test_job_scheduler_health_bands_from_config(monkeypatch):
    """Device-health bands and default score come from job_scheduler config."""
    from ai import job_scheduler

    cfg = {
        "job_scheduler": {
            "success_probability": {
                "device_health": {
                    "positive_above": 0.9,
                    "neutral_above": 0.5,
                    "default_score": 60,
                }
            }
        }
    }
    monkeypatch.setattr(job_scheduler, "load_ai_config", lambda: cfg)
    scheduler = job_scheduler.PredictiveJobScheduler()
    assert scheduler.device_health_positive_above == 0.9
    assert scheduler.device_health_neutral_above == 0.5
    assert scheduler.device_health_default_score == 60

    monkeypatch.setattr(job_scheduler, "load_ai_config", lambda: {})
    scheduler = job_scheduler.PredictiveJobScheduler()
    assert scheduler.device_health_positive_above == 0.8
    assert scheduler.device_health_neutral_above == 0.6
    assert scheduler.device_health_default_score == 70


def test_autonomy_gates_from_config(monkeypatch):
    """Lower configured gates let an action type reach Level 2 sooner."""
    controller = autonomy.AutonomyController()
    level = controller.update_level("restart_service", sample_count=10, success_rate=1)
    assert level.level == 1  # default gate needs 50 samples

    _patch_ai_config(monkeypatch, {"agent": {"autonomy": {"level_2_min_samples": 5}}})
    controller = autonomy.AutonomyController()
    level = controller.update_level("restart_service", sample_count=10, success_rate=1)
    assert level.level == 2


def test_max_devices_per_plan_from_config(monkeypatch):
    """The plan blast radius comes from agent.max_devices_per_plan."""
    _patch_ai_config(monkeypatch, {"agent": {"max_devices_per_plan": 2}})
    assert policy._configured_max_devices() == 2
    _patch_ai_config(monkeypatch, {})
    assert policy._configured_max_devices() == policy.MAX_DEVICES_PER_PLAN


# ---------------------------------------------------------------------------
# backend settings: pulse bands, crash window, auth env parsing
# ---------------------------------------------------------------------------


def test_device_settings_pulse_and_crash_window(monkeypatch):
    """Pulse bands and the crash window keep the old defaults, env overrides."""
    from homepot.config import DeviceSettings

    defaults = DeviceSettings()
    assert defaults.pulse_busy_above == 80
    assert defaults.pulse_working_above == 20
    assert defaults.crash_restart_window_seconds == 300

    monkeypatch.setenv("PULSE_BUSY_ABOVE", "90")
    monkeypatch.setenv("CRASH_RESTART_WINDOW_SECONDS", "120")
    overridden = DeviceSettings()
    assert overridden.pulse_busy_above == 90
    assert overridden.crash_restart_window_seconds == 120


def test_auth_env_int_parsing(monkeypatch):
    """Empty or invalid token-lifetime env values fall back to the default."""
    from homepot.app.auth_utils import _env_positive_int

    for raw in ("", "abc", "-3"):
        monkeypatch.setenv("HOMEPOT_TEST_INT", raw)
        assert _env_positive_int("HOMEPOT_TEST_INT", 7) == 7
    monkeypatch.setenv("HOMEPOT_TEST_INT", "12")
    assert _env_positive_int("HOMEPOT_TEST_INT", 7) == 12


# ---------------------------------------------------------------------------
# EventStore database URL
# ---------------------------------------------------------------------------


def test_event_store_uses_backend_url_without_async_driver(monkeypatch):
    """The event store reuses DATABASE__URL with a sync driver."""
    from ai.event_store import EventStore
    import homepot.config as config_module

    fake = SimpleNamespace(
        database=SimpleNamespace(url="postgresql+asyncpg://u@h:5432/db")
    )
    monkeypatch.setattr(config_module, "get_settings", lambda: fake)
    assert EventStore._backend_database_url() == "postgresql://u@h:5432/db"


def test_event_store_falls_back_to_cache_only_with_warning(monkeypatch, caplog):
    """Without backend settings the store logs a warning and returns None."""
    from ai.event_store import EventStore
    import homepot.config as config_module

    def broken():
        raise RuntimeError("no settings")

    monkeypatch.setattr(config_module, "get_settings", broken)
    with caplog.at_level(logging.WARNING, logger="ai.event_store"):
        assert EventStore._backend_database_url() is None
    assert "cache-only" in caplog.text


def test_event_store_does_not_create_tables_in_backend_db(tmp_path, monkeypatch):
    """The backend owns its schema; the event store must not create tables."""
    from sqlalchemy import inspect

    from ai.event_store import EventStore
    import homepot.config as config_module

    db_file = tmp_path / "backend.db"
    url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    fake = SimpleNamespace(database=SimpleNamespace(url=url))
    monkeypatch.setattr(config_module, "get_settings", lambda: fake)

    store = EventStore()
    assert store.engine is not None
    assert "device_metrics" not in inspect(store.engine).get_table_names()
    store.engine.dispose()


# ---------------------------------------------------------------------------
# Device side: agent-config.json alert_thresholds
# ---------------------------------------------------------------------------


@pytest.fixture
def restore_alert_thresholds():
    """Reset the agent thresholds after each test."""
    yield
    alerts.configure_alert_thresholds(None)


def test_shipped_agent_thresholds_match_fallbacks():
    """DEFAULT_ALERT_THRESHOLDS equals alert_thresholds in agent-config.json."""
    with open(AGENT_CONFIG_PATH) as f:
        shipped = json.load(f)["alert_thresholds"]
    assert {k: float(v) for k, v in shipped.items()} == alerts.DEFAULT_ALERT_THRESHOLDS


def test_agent_config_reaches_alert_thresholds(
    tmp_path, monkeypatch, restore_alert_thresholds
):
    """Loading agent-config.json makes its alert_thresholds the active set."""
    from homepot.agent import real_device_agent
    from homepot.agent.utils import command_poller

    with open(AGENT_CONFIG_PATH) as f:
        cfg = json.load(f)
    cfg["alert_thresholds"]["cpu"] = 70
    path = tmp_path / "agent-config.json"
    path.write_text(json.dumps(cfg))
    monkeypatch.setenv("HOMEPOT_AGENT_CONFIG", str(path))
    monkeypatch.delenv("HOMEPOT_BACKEND_URL", raising=False)
    monkeypatch.setattr(
        real_device_agent,
        "create_credential_storage",
        lambda: SimpleNamespace(is_provisioned=lambda: False),
    )

    real_device_agent.load_agent_config()
    active = alerts.get_alert_thresholds()
    assert active["cpu"] == 70.0
    assert active["memory"] == float(cfg["alert_thresholds"]["memory"])

    # The health_check command uses the same numbers: 75% CPU now fails.
    monkeypatch.setattr(
        "homepot.agent.utils.telemetry.collect_system_telemetry",
        lambda: {"cpu_usage": 75.0, "memory_usage": 10.0, "disk_usage": 10.0},
    )
    result = command_poller._run_health_check({"tests": ["cpu"]})
    assert result["result"]["results"]["cpu"]["status"] == "fail"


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
    assert merged["cpu"] == alerts.DEFAULT_ALERT_THRESHOLDS["cpu"]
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
