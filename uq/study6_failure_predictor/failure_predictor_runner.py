"""Thin model wrapper for EasyVVUQ — Failure Predictor study.

EasyVVUQ runs this script once per sample, each time in an isolated working
directory that already contains a populated ``input.json`` file.  The script:

1. Reads ``input.json`` (written by EasyVVUQ's GenericEncoder).
2. Calls the Failure Predictor's scoring logic (a pure, deterministic
   weighted combination of four risk factors).
3. Writes the QoIs to ``output.json`` (parsed by EasyVVUQ's JSONDecoder).

The scoring logic mirrors ``FailurePredictor.predict_device_failure()`` in
``ai/failure_predictor.py`` but is extracted as a pure function so it can
run without a database or async context.

Usage (normally invoked automatically by EasyVVUQ, but also runnable manually):

    HOMEPOT_PATH=/path/to/homepot-client python failure_predictor_runner.py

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
# Read sample inputs written by EasyVVUQ's GenericEncoder
# ---------------------------------------------------------------------------
with open("input.json") as fh:
    params = json.load(fh)

# GenericEncoder injects an "outfile" key — remove it before scoring
params.pop("outfile", None)

resource_risk = float(params["resource_risk"])
error_risk = float(params["error_risk"])
state_risk = float(params["state_risk"])
health_risk = float(params["health_risk"])

# ---------------------------------------------------------------------------
# Run the model (mirrors FailurePredictor.predict_device_failure scoring)
# ---------------------------------------------------------------------------
# Weights and risk bands are read from ``failure_prediction`` in
# ``ai/config.yaml`` with the same fallbacks as ``FailurePredictor.__init__``,
# so the study always scores with the values the live predictor uses.
from ai.config import load_ai_config  # noqa: E402

_cfg = (load_ai_config() or {}).get("failure_prediction", {}) or {}
_weights = _cfg.get("factor_weights", {}) or {}
_bands = _cfg.get("risk_bands", {}) or {}
W_RESOURCE = float(_weights.get("resource", 0.35))
W_ERROR = float(_weights.get("error", 0.30))
W_STATE = float(_weights.get("state", 0.20))
W_HEALTH = float(_weights.get("health", 0.15))
BAND_CRITICAL = float(_bands.get("critical", 0.8))
BAND_HIGH = float(_bands.get("high", 0.5))
BAND_MEDIUM = float(_bands.get("medium", 0.2))

risk_score = 0.0
risk_score += resource_risk * W_RESOURCE  # Factor 1: Resource trends
risk_score += error_risk * W_ERROR  # Factor 2: Error frequency/severity
risk_score += state_risk * W_STATE  # Factor 3: State transition instability
risk_score += health_risk * W_HEALTH  # Factor 4: Historical health score

failure_probability = min(1.0, max(0.0, risk_score))

if failure_probability > BAND_CRITICAL:
    risk_level = "critical"
elif failure_probability > BAND_HIGH:
    risk_level = "high"
elif failure_probability > BAND_MEDIUM:
    risk_level = "medium"
else:
    risk_level = "low"

# Numeric risk level for QoI (ordinal)
risk_level_num = {"low": 0, "medium": 1, "high": 2, "critical": 3}[risk_level]

# ---------------------------------------------------------------------------
# Write QoIs for EasyVVUQ's JSONDecoder
# ---------------------------------------------------------------------------
output = {
    "failure_probability": failure_probability,
    "risk_level": risk_level_num,
}

with open("output.json", "w") as fh:
    json.dump(output, fh)

print(f"failure_probability={failure_probability:.4f}  risk_level={risk_level}")
