"""Study 4 scenario definitions (chaospy distributions per input).

Shared by the EasyVVUQ campaign (``run_extended_uq.py``) and the in-process reference
check (``uq/common/reference_sobol.py``), so both always use the same ranges.
"""

import chaospy as cp

# Ranges derived from _generate_metrics_for_scenario() in
# DeviceSimulatorEndpoint.py for the original seven metrics, plus scenario-
# appropriate ranges for the new device-health signals (battery, temperature,
# CPU speed, Wi-Fi RSSI) so that each scenario exercises both sides of the
# detector's new thresholds.
#
# For nominally-fixed-at-zero parameters (e.g. offline resource metrics) we
# use cp.Uniform(0, _EPS) so the parameter participates in the Saltelli plan
# but never crosses any detector threshold.  Its Sobol index will be ~0,
# confirming it contributes no variance — as expected.

_EPS = 0.001  # near-zero range for "always-off" parameters

SCENARIOS: dict[str, dict[str, cp.Distribution]] = {
    "healthy": {
        "cpu_percent": cp.Uniform(50.0, 70.0),
        "memory_percent": cp.Uniform(60.0, 75.0),
        "disk_percent": cp.Uniform(50.0, 65.0),
        "error_rate": cp.Uniform(0.000, 0.020),
        "network_latency_ms": cp.Uniform(20.0, 50.0),
        "flapping_count": cp.Uniform(0.0, 1.0),
        "consecutive_failures": cp.Uniform(0.0, _EPS),
        "battery_percent": cp.Uniform(80.0, 100.0),
        "cpu_temp_c": cp.Uniform(40.0, 60.0),
        "cpu_speed_mhz": cp.Uniform(2000.0, 2400.0),
        "wifi_signal_dbm": cp.Uniform(-50.0, -30.0),
    },
    "high_cpu": {
        "cpu_percent": cp.Uniform(85.0, 95.0),
        "memory_percent": cp.Uniform(70.0, 80.0),
        "disk_percent": cp.Uniform(55.0, 70.0),
        "error_rate": cp.Uniform(0.012, 0.047),
        "network_latency_ms": cp.Uniform(50.0, 100.0),
        "flapping_count": cp.Uniform(1.0, 3.0),
        "consecutive_failures": cp.Uniform(0.0, 1.0),
        "battery_percent": cp.Uniform(60.0, 85.0),
        "cpu_temp_c": cp.Uniform(70.0, 85.0),
        "cpu_speed_mhz": cp.Uniform(1800.0, 2300.0),
        "wifi_signal_dbm": cp.Uniform(-55.0, -40.0),
    },
    "low_memory": {
        "cpu_percent": cp.Uniform(65.0, 80.0),
        "memory_percent": cp.Uniform(90.0, 95.0),
        "disk_percent": cp.Uniform(60.0, 75.0),
        "error_rate": cp.Uniform(0.033, 0.125),
        "network_latency_ms": cp.Uniform(40.0, 80.0),
        "flapping_count": cp.Uniform(1.0, 3.0),
        "consecutive_failures": cp.Uniform(0.0, 2.0),
        "battery_percent": cp.Uniform(50.0, 75.0),
        "cpu_temp_c": cp.Uniform(55.0, 70.0),
        "cpu_speed_mhz": cp.Uniform(1900.0, 2300.0),
        "wifi_signal_dbm": cp.Uniform(-60.0, -45.0),
    },
    "high_errors": {
        "cpu_percent": cp.Uniform(60.0, 75.0),
        "memory_percent": cp.Uniform(70.0, 85.0),
        "disk_percent": cp.Uniform(65.0, 80.0),
        "error_rate": cp.Uniform(0.125, 0.600),
        "network_latency_ms": cp.Uniform(80.0, 150.0),
        "flapping_count": cp.Uniform(2.0, 5.0),
        "consecutive_failures": cp.Uniform(1.0, 4.0),
        "battery_percent": cp.Uniform(40.0, 70.0),
        "cpu_temp_c": cp.Uniform(60.0, 75.0),
        "cpu_speed_mhz": cp.Uniform(1700.0, 2200.0),
        "wifi_signal_dbm": cp.Uniform(-70.0, -50.0),
    },
    "degraded": {
        "cpu_percent": cp.Uniform(85.0, 95.0),
        "memory_percent": cp.Uniform(85.0, 92.0),
        "disk_percent": cp.Uniform(75.0, 90.0),
        "error_rate": cp.Uniform(0.125, 0.650),
        "network_latency_ms": cp.Uniform(100.0, 200.0),
        "flapping_count": cp.Uniform(3.0, 7.0),
        "consecutive_failures": cp.Uniform(2.0, 6.0),
        "battery_percent": cp.Uniform(20.0, 50.0),
        "cpu_temp_c": cp.Uniform(80.0, 95.0),
        "cpu_speed_mhz": cp.Uniform(800.0, 1400.0),
        "wifi_signal_dbm": cp.Uniform(-95.0, -80.0),
    },
    "offline": {
        "cpu_percent": cp.Uniform(0.0, _EPS),
        "memory_percent": cp.Uniform(0.0, _EPS),
        "disk_percent": cp.Uniform(0.0, _EPS),
        "error_rate": cp.Uniform(0.0, _EPS),
        "network_latency_ms": cp.Uniform(0.0, _EPS),
        "flapping_count": cp.Uniform(5.0, 10.0),
        "consecutive_failures": cp.Uniform(6.0, 15.0),
        "battery_percent": cp.Uniform(0.0, _EPS),
        "cpu_temp_c": cp.Uniform(0.0, _EPS),
        "cpu_speed_mhz": cp.Uniform(0.0, _EPS),
        "wifi_signal_dbm": cp.Uniform(-100.0, -99.0),
    },
}

SCENARIO_ORDER = [
    "healthy",
    "high_cpu",
    "low_memory",
    "high_errors",
    "degraded",
    "offline",
]
