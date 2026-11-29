"""Pure-Python Gate B evaluator for EasyVVUQ.

EasyVVUQ runs this script once per sample, each time in an isolated working
directory that already contains a populated ``input.json`` file.  The script:

1. Reads ``input.json`` (written by EasyVVUQ's GenericEncoder).
2. Generates synthetic fleet telemetry data for the given scenario.
3. Evaluates Gate B's core logic (connectivity, completeness, freshness,
   continuity, gap checks, validity) with the sampled thresholds.
4. Writes the QoIs to ``output.json`` (parsed by EasyVVUQ's JSONDecoder).

The synthetic data is fixed per scenario; only the thresholds are varied.
This lets the UQ study answer: "how sensitive is Gate B's pass/fail and
trust score to each threshold, for a given data-quality level?"

Usage (normally invoked automatically by EasyVVUQ, but also runnable manually):

    HOMEPOT_PATH=/path/to/homepot-client python gate_b_runner.py

``HOMEPOT_PATH`` defaults to two directories above this script's location
(i.e. the homepot-client root).
"""

import json
import logging
import os
import sys

logging.basicConfig(level=logging.WARNING)

# ---------------------------------------------------------------------------
# Locate the homepot-client root
# ---------------------------------------------------------------------------
_HOMEPOT_PATH = os.environ.get(
    "HOMEPOT_PATH", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
)
if _HOMEPOT_PATH not in sys.path:
    sys.path.insert(0, _HOMEPOT_PATH)

# ---------------------------------------------------------------------------
# Synthetic fleet data per scenario
# ---------------------------------------------------------------------------
# Each scenario describes a fleet of devices with known telemetry quality.
# The values are the inputs that Gate B's DB queries would return.

_SCENARIOS: dict[str, dict] = {
    "healthy": {
        "n_devices": 10,
        "null_ratio": 0.0,
        "max_gap_seconds": 30.0,
        "freshness_age_seconds": 60.0,
        "range_violations": 0,
        "online_count": 10,
        "offline_count": 0,
        "total_rows": 100,
    },
    "stale": {
        "n_devices": 10,
        "null_ratio": 0.0,
        "max_gap_seconds": 30.0,
        "freshness_age_seconds": 600.0,
        "range_violations": 0,
        "online_count": 10,
        "offline_count": 0,
        "total_rows": 100,
    },
    "gappy": {
        "n_devices": 10,
        "null_ratio": 0.0,
        "max_gap_seconds": 300.0,
        "freshness_age_seconds": 60.0,
        "range_violations": 0,
        "online_count": 10,
        "offline_count": 0,
        "total_rows": 100,
    },
    "incomplete": {
        "n_devices": 10,
        "null_ratio": 0.15,
        "max_gap_seconds": 30.0,
        "freshness_age_seconds": 60.0,
        "range_violations": 0,
        "online_count": 10,
        "offline_count": 0,
        "total_rows": 100,
    },
    "invalid": {
        "n_devices": 10,
        "null_ratio": 0.0,
        "max_gap_seconds": 30.0,
        "freshness_age_seconds": 60.0,
        "range_violations": 5,
        "online_count": 10,
        "offline_count": 0,
        "total_rows": 100,
    },
    "degraded": {
        "n_devices": 10,
        "null_ratio": 0.1,
        "max_gap_seconds": 200.0,
        "freshness_age_seconds": 400.0,
        "range_violations": 2,
        "online_count": 8,
        "offline_count": 2,
        "total_rows": 100,
    },
}


def _evaluate_gate_b(
    freshness_max_age_seconds: float,
    continuity_gap_seconds: float,
    sustained_gap_seconds: float,
    completeness_max_null_ratio: float,
    telemetry_checks: bool,
    connectivity_required: bool,
    fleet: dict,
) -> tuple[float, float, float]:
    """Evaluate Gate B's core logic on synthetic fleet data.

    Returns (gate_passed, composite_score, trust_score).
    """
    checks_passed = 0
    total_checks = 0

    # 1. Connectivity check
    total_checks += 1
    if connectivity_required:
        if fleet["online_count"] > 0:
            checks_passed += 1
    else:
        checks_passed += 1  # observed, always passes

    if telemetry_checks:
        # 2. Completeness check (null ratio)
        total_checks += 1
        null_ratio = fleet["null_ratio"]
        if null_ratio <= completeness_max_null_ratio:
            checks_passed += 1

        # 3. Freshness check
        total_checks += 1
        freshness_age = fleet["freshness_age_seconds"]
        if freshness_age <= freshness_max_age_seconds:
            checks_passed += 1

        # 4. Continuity check (max gap)
        total_checks += 1
        max_gap = fleet["max_gap_seconds"]
        if max_gap <= continuity_gap_seconds:
            checks_passed += 1

        # 5. Gap checks (sustained gaps)
        total_checks += 1
        sustained_gaps = 1 if max_gap > sustained_gap_seconds else 0
        if sustained_gaps == 0:
            checks_passed += 1

        # 6. Validity check (range violations)
        total_checks += 1
        if fleet["range_violations"] == 0:
            checks_passed += 1

    # Per-device digest (informational, always passes)
    total_checks += 1
    checks_passed += 1

    gate_passed = 1.0 if (checks_passed == total_checks) else 0.0
    composite_score = checks_passed / total_checks if total_checks > 0 else 1.0

    # Trust score: capped by Mode 2 ceiling (0.5) for non-actionable mode
    trust_ceiling = 0.5  # Mode 2: Best-effort analytics
    trust_score = (
        composite_score if gate_passed else min(composite_score, trust_ceiling)
    )

    return gate_passed, composite_score, trust_score


# ---------------------------------------------------------------------------
# Read sample inputs
# ---------------------------------------------------------------------------
with open("input.json") as fh:
    params = json.load(fh)

params.pop("outfile", None)

# Cast to appropriate types
float_keys = [
    "freshness_max_age_seconds",
    "continuity_gap_seconds",
    "sustained_gap_seconds",
    "completeness_max_null_ratio",
]
for k in float_keys:
    if k in params:
        params[k] = float(params[k])

# Booleans may arrive as strings from the encoder
for k in ("telemetry_checks", "connectivity_required"):
    if k in params and isinstance(params[k], str):
        params[k] = params[k].lower() == "true"

scenario = params.get("scenario", "healthy")
if scenario not in _SCENARIOS:
    scenario = "healthy"

fleet = _SCENARIOS[scenario]

# ---------------------------------------------------------------------------
# Evaluate
# ---------------------------------------------------------------------------
gate_passed, composite_score, trust_score = _evaluate_gate_b(
    freshness_max_age_seconds=params["freshness_max_age_seconds"],
    continuity_gap_seconds=params["continuity_gap_seconds"],
    sustained_gap_seconds=params["sustained_gap_seconds"],
    completeness_max_null_ratio=params["completeness_max_null_ratio"],
    telemetry_checks=params.get("telemetry_checks", True),
    connectivity_required=params.get("connectivity_required", True),
    fleet=fleet,
)

# ---------------------------------------------------------------------------
# Write QoIs
# ---------------------------------------------------------------------------
output = {
    "gate_passed": gate_passed,
    "composite_score": composite_score,
    "trust_score": trust_score,
}

with open("output.json", "w") as fh:
    json.dump(output, fh)

print(
    f"gate_passed={gate_passed}  composite={composite_score:.3f}  "
    f"trust={trust_score:.3f}"
)
