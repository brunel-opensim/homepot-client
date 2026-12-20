"""Study 2 scenario definitions (chaospy distributions per input).

Shared by the EasyVVUQ campaign (``run_simulator_uq.py``) and the in-process reference
check (``uq/common/reference_sobol.py``), so both always use the same ranges.
"""

import chaospy as cp

# Ranges derived from _generate_metrics_for_scenario() in
# DeviceSimulatorEndpoint.py.  error_rate = errors_count / transactions_count
# (range extremes from the simulator).  flapping_count and
# consecutive_failures are assigned scenario-appropriate ranges.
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
        "error_rate": cp.Uniform(0.000, 0.020),  # always < 5% threshold
        "network_latency_ms": cp.Uniform(20.0, 50.0),  # always < 200ms threshold
        "flapping_count": cp.Uniform(0.0, 1.0),  # always < 5 threshold
        "consecutive_failures": cp.Uniform(0.0, _EPS),  # always < 3 threshold
    },
    "high_cpu": {
        "cpu_percent": cp.Uniform(85.0, 95.0),  # fires ~52% (threshold 90)
        "memory_percent": cp.Uniform(70.0, 80.0),
        "disk_percent": cp.Uniform(55.0, 70.0),
        "error_rate": cp.Uniform(0.012, 0.047),  # always < 5% threshold
        "network_latency_ms": cp.Uniform(50.0, 100.0),
        "flapping_count": cp.Uniform(1.0, 3.0),
        "consecutive_failures": cp.Uniform(0.0, 1.0),
    },
    "low_memory": {
        "cpu_percent": cp.Uniform(65.0, 80.0),
        "memory_percent": cp.Uniform(90.0, 95.0),  # fires ~100% (always > 90)
        "disk_percent": cp.Uniform(60.0, 75.0),
        "error_rate": cp.Uniform(0.033, 0.125),  # sometimes > 5% threshold
        "network_latency_ms": cp.Uniform(40.0, 80.0),
        "flapping_count": cp.Uniform(1.0, 3.0),
        "consecutive_failures": cp.Uniform(0.0, 2.0),
    },
    "high_errors": {
        "cpu_percent": cp.Uniform(60.0, 75.0),
        "memory_percent": cp.Uniform(70.0, 85.0),
        "disk_percent": cp.Uniform(65.0, 80.0),
        "error_rate": cp.Uniform(0.125, 0.600),  # always > 5% threshold
        "network_latency_ms": cp.Uniform(80.0, 150.0),
        "flapping_count": cp.Uniform(2.0, 5.0),  # straddles threshold of 5
        "consecutive_failures": cp.Uniform(1.0, 4.0),  # straddles threshold of 3
    },
    "degraded": {
        "cpu_percent": cp.Uniform(85.0, 95.0),
        "memory_percent": cp.Uniform(85.0, 92.0),
        "disk_percent": cp.Uniform(75.0, 90.0),  # straddles 90% threshold
        "error_rate": cp.Uniform(0.125, 0.650),
        "network_latency_ms": cp.Uniform(100.0, 200.0),  # straddles 200ms threshold
        "flapping_count": cp.Uniform(3.0, 7.0),  # straddles threshold of 5
        "consecutive_failures": cp.Uniform(2.0, 6.0),  # straddles threshold of 3
    },
    "offline": {
        # Resource metrics all 0 — unreachable device; only stability checks fire.
        "cpu_percent": cp.Uniform(0.0, _EPS),
        "memory_percent": cp.Uniform(0.0, _EPS),
        "disk_percent": cp.Uniform(0.0, _EPS),
        "error_rate": cp.Uniform(0.0, _EPS),
        "network_latency_ms": cp.Uniform(0.0, _EPS),
        "flapping_count": cp.Uniform(5.0, 10.0),  # always > 5 threshold
        "consecutive_failures": cp.Uniform(6.0, 15.0),  # always >= 3 threshold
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
