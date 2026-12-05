"""Tests for AI Service components (Anomaly Detection & API).

These tests use MOCKING to avoid needing a real LLM or Vector DB running.
"""

import builtins
import importlib
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

# Add the workspace root to sys.path so we can import 'ai' as a package
current_dir = os.path.dirname(os.path.abspath(__file__))
workspace_root = os.path.abspath(os.path.join(current_dir, "../../"))
if workspace_root not in sys.path:
    sys.path.insert(0, workspace_root)

# Now we can import from the ai package
from ai.anomaly_detection import AnomalyDetector  # noqa: E402

# ==========================================
# 1. Test Anomaly Detector (Pure Logic)
# ==========================================


def test_anomaly_detector_initialization():
    """Test that detector loads defaults if config is missing."""
    detector = AnomalyDetector(config_path="non_existent.yaml")
    assert detector.sensitivity == 0.8
    assert detector.thresholds["cpu_percent"] == 90.0


def test_anomaly_detector_score_weights_from_config(tmp_path):
    """Per-signal score weights are read from anomaly_detection.score_weights."""
    import yaml

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "anomaly_detection": {
                    "sensitivity": 1.0,
                    "score_weights": {"cpu_percent": 0.9},
                }
            }
        )
    )
    detector = AnomalyDetector(config_path=str(config_path))
    # CPU 95% > default 90.0 threshold, so the custom weight applies.
    score, _ = detector.check_anomaly({"cpu_percent": 95.0})
    assert score == 0.9


def test_anomaly_detector_normal_metrics():
    """Test that normal metrics return 0.0 score."""
    detector = AnomalyDetector()
    normal_metrics = {
        "cpu_percent": 50.0,
        "memory_percent": 60.0,
        "disk_percent": 40.0,
        "error_rate": 0.0,
        "network_latency_ms": 50.0,
    }
    score, reasons = detector.check_anomaly(normal_metrics)
    assert score == 0.0
    assert len(reasons) == 0


def test_anomaly_detector_high_cpu():
    """Test that high CPU triggers an anomaly score."""
    # sensitivity=1.0 isolates the raw per-signal weights from the sensitivity
    # scaling applied on top.
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"cpu_percent": 95.0, "memory_percent": 50.0}  # Above 90.0 threshold
    score, reasons = detector.check_anomaly(metrics)
    assert score > 0.0
    assert score == 0.2  # Based on the logic we wrote (0.2 for CPU)
    assert len(reasons) > 0


def test_anomaly_detector_sensitivity_scales_score():
    """Test that sensitivity scales the final anomaly score."""
    metrics = {"cpu_percent": 95.0, "memory_percent": 50.0}  # raw CPU score 0.2
    assert AnomalyDetector(sensitivity=1.0).check_anomaly(metrics)[0] == 0.2
    assert AnomalyDetector(sensitivity=0.5).check_anomaly(metrics)[0] == 0.1
    assert AnomalyDetector(sensitivity=0.0).check_anomaly(metrics)[0] == 0.0


def test_anomaly_detector_capped_score():
    """Test that anomaly score is capped at 1.0."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {
        "cpu_percent": 99.0,  # +0.2
        "error_rate": 0.5,  # +0.5
        "network_latency_ms": 2000,  # +0.4
    }
    # Sum is 1.1, but should be capped at 1.0
    score, reasons = detector.check_anomaly(metrics)
    assert score == 1.0


def test_anomaly_detector_flapping():
    """Flapping (state transitions) triggers an anomaly score."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"flapping_count": 10.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.6
    assert any("Instability" in r for r in reasons)


def test_anomaly_detector_connectivity_offline():
    """An offline (no heartbeat) device triggers an anomaly score."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"connectivity_offline": True}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.4
    assert any("offline" in r.lower() for r in reasons)


def test_anomaly_detector_no_telemetry():
    """Missing telemetry triggers an anomaly score."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"no_telemetry": True}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.3
    assert any("No telemetry" in r for r in reasons)


def test_anomaly_detector_low_battery():
    """Low battery (not charging) triggers an anomaly score."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"battery_percent": 10.0, "battery_charging": False}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.3
    assert any("Low Battery" in r for r in reasons)


def test_anomaly_detector_low_battery_charging():
    """A low battery that is charging still flags (conservative)."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"battery_percent": 10.0, "battery_charging": True}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.3
    assert any("Low Battery" in r for r in reasons)


def test_anomaly_detector_low_battery_absent():
    """A missing battery_percent does not trigger the low-battery signal."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"battery_charging": False}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.0


def test_anomaly_detector_battery_degraded():
    """A degraded battery (low state-of-health) triggers an anomaly."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"battery_soh_percent": 70.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.3
    assert any("Battery Degraded" in r for r in reasons)


def test_anomaly_detector_battery_healthy_soh():
    """A healthy state-of-health does not trigger the degraded signal."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"battery_soh_percent": 95.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.0


def test_anomaly_detector_high_battery_cycles():
    """A high battery cycle count triggers an anomaly."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"battery_cycle_count": 600}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.2
    assert any("Battery Cycle Count" in r for r in reasons)


def test_anomaly_detector_high_temperature():
    """A high CPU temperature triggers an anomaly score."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"cpu_temp_c": 92.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.3
    assert any("High Temperature" in r for r in reasons)


def test_anomaly_detector_high_system_temperature():
    """A high system temperature triggers when no CPU temp is available."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"system_temp_c": 90.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.3
    assert any("High System Temperature" in r for r in reasons)


def test_anomaly_detector_cpu_throttled():
    """A CPU running well below its max triggers a throttling score."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"cpu_speed_mhz": 400.0, "cpu_speed_max_mhz": 2400.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.2
    assert any("CPU Throttled" in r for r in reasons)


def test_anomaly_detector_cpu_not_throttled():
    """A CPU at full speed does not trigger the throttling signal."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"cpu_speed_mhz": 2000.0, "cpu_speed_max_mhz": 2400.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.0
    assert all("CPU Throttled" not in r for r in reasons)


def test_anomaly_detector_cpu_throttle_no_max():
    """Without a max speed reference, the throttling signal is skipped."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"cpu_speed_mhz": 400.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.0
    assert all("CPU Throttled" not in r for r in reasons)


def test_anomaly_detector_weak_wifi_signal():
    """A weak Wi-Fi RSSI triggers an anomaly score."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"wifi_signal_dbm": -90.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.2
    assert any("Weak Wi-Fi Signal" in r for r in reasons)


def test_anomaly_detector_strong_wifi_signal():
    """A strong Wi-Fi RSSI does not trigger the weak-signal score."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {"wifi_signal_dbm": -50.0}
    score, reasons = detector.check_anomaly(metrics)
    assert score == 0.0
    assert all("Weak Wi-Fi Signal" not in r for r in reasons)


def test_anomaly_detector_new_signals_capped():
    """All four new signals together are capped at 1.0."""
    detector = AnomalyDetector(sensitivity=1.0)
    metrics = {
        "battery_percent": 5.0,
        "cpu_temp_c": 95.0,
        "cpu_speed_mhz": 300.0,
        "cpu_speed_max_mhz": 2400.0,
        "wifi_signal_dbm": -95.0,
    }
    score, reasons = detector.check_anomaly(metrics)
    # 0.3 + 0.3 + 0.2 + 0.2 = 1.0
    assert score == 1.0
    assert len(reasons) == 4


def test_anomaly_detector_antivirus_disabled():
    """A disabled antivirus contributes 0.4 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"av_status": "no"})
    assert score == 0.4
    assert any("Antivirus Disabled" in r for r in reasons)


def test_anomaly_detector_no_antivirus_installed():
    """A host with no antivirus contributes 0.2."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"av_status": "none"})
    assert score == 0.2
    assert any("No Antivirus Installed" in r for r in reasons)


def test_anomaly_detector_real_time_protection_off():
    """Disabled real-time protection contributes 0.4."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"av_real_time_protection": "no"})
    assert score == 0.4
    assert any("Real-Time Protection Disabled" in r for r in reasons)


def test_anomaly_detector_firewall_disabled():
    """A disabled firewall contributes 0.3 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"firewall_status": "no"})
    assert score == 0.3
    assert any("Firewall Disabled" in r for r in reasons)


def test_anomaly_detector_disk_encryption_disabled():
    """Disabled disk encryption contributes 0.5 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"disk_encryption_status": "no"})
    assert score == 0.5
    assert any("Disk Encryption Disabled" in r for r in reasons)


def test_anomaly_detector_disk_encryption_partial():
    """Partial disk encryption contributes 0.3 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"disk_encryption_status": "partial"})
    assert score == 0.3
    assert any("Disk Encryption Partial" in r for r in reasons)


def test_anomaly_detector_secure_boot_disabled():
    """Disabled Secure Boot contributes 0.2 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"secure_boot_status": "no"})
    assert score == 0.2
    assert any("Secure Boot Disabled" in r for r in reasons)


def test_anomaly_detector_pending_reboot():
    """A pending reboot contributes 0.3 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"pending_reboot": "yes"})
    assert score == 0.3
    assert any("Pending Reboot Required" in r for r in reasons)


def test_anomaly_detector_pending_updates():
    """Pending OS updates contribute 0.2 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"pending_update_count": 4})
    assert score == 0.2
    assert any("Pending OS Updates" in r for r in reasons)


def test_anomaly_detector_app_service_stopped():
    """A stopped monitored service contributes 0.4 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"app_service_status": "stopped"})
    assert score == 0.4
    assert any("Monitored Service Stopped" in r for r in reasons)


def test_anomaly_detector_clock_skew():
    """A large clock skew contributes 0.3 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"clock_skew_seconds": 400})
    assert score == 0.3
    assert any("Clock Skew" in r for r in reasons)


def test_anomaly_detector_network_quality_poor():
    """Poor network quality contributes 0.3 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"network_quality_status": "poor"})
    assert score == 0.3
    assert any("Poor Network Quality" in r for r in reasons)


def test_anomaly_detector_smart_disk_warning():
    """A SMART disk warning contributes 0.3 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"smart_disk_status": "warning"})
    assert score == 0.3
    assert any("Disk Health Warning" in r for r in reasons)


def test_anomaly_detector_smart_disk_failing():
    """A failing SMART disk contributes 0.6 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"smart_disk_status": "failing"})
    assert score == 0.6
    assert any("Disk Health Failing" in r for r in reasons)


def test_anomaly_detector_thermal_throttling():
    """Active thermal throttling contributes 0.3 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"thermal_throttling": "yes"})
    assert score == 0.3
    assert any("Thermal Throttling Active" in r for r in reasons)


def test_anomaly_detector_stale_definitions():
    """Definitions older than the configured threshold contribute 0.3."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"av_definitions_age_days": 45})
    assert score == 0.3
    assert any("Stale Virus Definitions" in r for r in reasons)


def test_anomaly_detector_fresh_definitions_ignored():
    """Definitions inside the threshold do not fire the stale signal."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"av_definitions_age_days": 3})
    assert score == 0.0
    assert all("Stale Virus Definitions" not in r for r in reasons)


def test_anomaly_detector_agent_file_integrity_mismatch():
    """An agent file-integrity mismatch contributes 0.6 and a clear reason."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"agent_file_integrity": "mismatch"})
    assert score == 0.6
    assert any("Agent File Integrity Mismatch" in r for r in reasons)


def test_anomaly_detector_agent_file_integrity_match_ignored():
    """A match or unknown integrity value does not fire the signal."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"agent_file_integrity": "match"})
    assert score == 0.0
    assert all("Agent File Integrity Mismatch" not in r for r in reasons)


def test_anomaly_detector_stale_os_updates():
    """OS updates older than the configured threshold contribute 0.2."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"os_security_update_age_days": 45})
    assert score == 0.2
    assert any("Stale OS Security Updates" in r for r in reasons)


def test_anomaly_detector_fresh_os_updates_ignored():
    """OS updates inside the threshold do not fire the stale signal."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"os_security_update_age_days": 3})
    assert score == 0.0
    assert all("Stale OS Security Updates" not in r for r in reasons)


def test_anomaly_detector_active_threats():
    """Active threats are the highest-weighted security signal (0.6)."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly({"active_threat_count": 2})
    assert score == 0.6
    assert any("Active Threats Detected" in r for r in reasons)


def test_anomaly_detector_security_unknown_ignored():
    """Unknown/missing security values never fire a signal."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly(
        {
            "av_status": "unknown",
            "av_real_time_protection": "unknown",
            "av_definitions_age_days": None,
            "active_threat_count": None,
            "firewall_status": "unknown",
            "agent_file_integrity": "unknown",
            "os_security_update_age_days": None,
        }
    )
    assert score == 0.0
    assert reasons == []


def test_anomaly_detector_security_signals_capped():
    """All security signals together cap at 1.0."""
    detector = AnomalyDetector(sensitivity=1.0)
    score, reasons = detector.check_anomaly(
        {
            "av_status": "no",
            "av_real_time_protection": "no",
            "av_definitions_age_days": 90,
            "active_threat_count": 1,
            "firewall_status": "no",
            "agent_file_integrity": "mismatch",
            "os_security_update_age_days": 90,
        }
    )
    assert score == 1.0
    assert len(reasons) == 7


# ==========================================
# 2. Test AI API (With Mocks)
# ==========================================


@pytest.mark.asyncio
async def test_analyze_endpoint_logic():
    """Test the /analyze endpoint logic without running real AI."""
    # Mock config loading to avoid FileNotFoundError
    mock_config = {
        "app": {
            "name": "Test App",
            "version": "1.0.0",
            "host": "localhost",
            "port": 8000,
        },
        "llm": {"model": "test-model"},
        "memory": {"chroma_path": "test-db", "collection_name": "test-col"},
    }

    # Capture original open
    original_open = builtins.open

    def open_side_effect(file, *args, **kwargs):
        if file == "config.yaml":
            # Return a file-like mock for config.yaml
            m = MagicMock()
            # Ensure it works as a context manager
            m.__enter__.return_value = m
            m.__exit__.return_value = None
            # Ensure read returns a string (empty is fine as we mock yaml.safe_load)
            m.read.return_value = ""
            return m
        return original_open(file, *args, **kwargs)

    # We must patch the dependencies BEFORE importing api, because api.py
    # instantiates classes at module level.
    with (
        patch("builtins.open", side_effect=open_side_effect),
        patch("yaml.safe_load", return_value=mock_config),
        patch("ai.device_memory.DeviceMemory"),
        patch("ai.llm.LLMService") as MockLLM,
        patch("ai.anomaly_detection.AnomalyDetector") as MockDetector,
    ):

        # Import api inside the patch context
        from ai import api

        # Force reload to ensure module-level code runs with patched dependencies
        importlib.reload(api)

        # Setup Mocks
        mock_llm_instance = MockLLM.return_value
        mock_llm_instance.generate_response.return_value = (
            "Mocked AI Analysis: CPU is high."
        )

        mock_detector_instance = MockDetector.return_value
        mock_detector_instance.check_anomaly.return_value = (0.8, ["High CPU"])

        # Create a request object
        from ai.api import AnalysisRequest

        request = AnalysisRequest(
            device_id="device-123",
            metrics={
                "cpu_percent": 95.0,
                "memory_percent": 60.0,
                "disk_percent": 40.0,
                "error_rate": 0.0,
                "network_latency_ms": 50.0,
            },
            context="User reported slowness.",
        )

        # Call the endpoint function directly
        response = await api.analyze_device(request)

        # Assertions
        assert response["status"] == "anomaly_detected"
        assert response["anomaly_score"] == 0.8
        assert "Mocked AI Analysis" in response["analysis"]

        # Verify interactions
        mock_detector_instance.check_anomaly.assert_called_once()
        mock_llm_instance.generate_response.assert_called_once()
        # Memory should be added
        api.memory_service.add_memory.assert_called_once()
