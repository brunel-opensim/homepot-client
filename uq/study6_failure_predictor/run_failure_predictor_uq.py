"""EasyVVUQ campaign: Sobol sensitivity analysis of FailurePredictor.

This script runs a UQ study on the Failure Prediction Engine:
  * Input parameters:  4 risk factors (Uniform distributions, 0-1)
  * Model:             FailurePredictor scoring logic (weighted combination)
  * QoIs:              failure_probability (0-1), risk_level (ordinal 0-3)
  * Analysis:          Polynomial Chaos Expansion (order 2), Sobol indices

The FailurePredictor combines four factors with hand-tuned weights:
  - Resource trends (CPU/Memory/Disk):  weight 0.35
  - Error frequency/severity:            weight 0.30
  - State transition instability:        weight 0.20
  - Historical health score:             weight 0.15

The score is capped at 1.0. Risk levels: low (<=0.2), medium (0.2-0.5),
high (0.5-0.8), critical (>0.8).

Prerequisites
-------------
1. Install EasyVVUQ in editable mode into the homepot venv (one-time setup):
       cd homepot-client
       .venv/bin/pip install -e /path/to/EasyVVUQ
   This installs easyvvuq and all its dependencies (chaospy, dill, etc.)
   directly into the homepot venv — no separate venv needed.

2. HOMEPOT_PATH (optional) — defaults to the homepot-client root detected
   from this script's location.

Run
---
    # From the homepot-client root:
    .venv/bin/python uq/study6_failure_predictor/run_failure_predictor_uq.py

Results are printed to stdout and (if matplotlib is available) saved as PNG
files inside uq/study6_failure_predictor/figs/.
"""

import os
from shutil import rmtree
import sys

try:
    import chaospy as cp
    import easyvvuq as uq
except ImportError as exc:
    print(
        "\nERROR: Could not import easyvvuq or chaospy.\n"
        "  Install EasyVVUQ into this venv with:\n"
        "    .venv/bin/pip install -e /path/to/EasyVVUQ\n",
        file=sys.stderr,
    )
    raise exc

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
import sys as _sys

import numpy as np

_hp = os.environ.get(
    "HOMEPOT_PATH",
    os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../..")),
)
if _hp not in _sys.path:
    _sys.path.insert(0, _hp)
from uq.common.results_export import save_results_json  # noqa: E402

UQ_DIR = os.path.dirname(os.path.abspath(__file__))
HOMEPOT_ROOT = os.environ.get(
    "HOMEPOT_PATH",
    os.path.abspath(os.path.join(UQ_DIR, "../..")),
)
CAMPAIGN_WORK_DIR = os.path.join(UQ_DIR, "campaign_failure_predictor")
FIGS_DIR = os.path.join(UQ_DIR, "figs")
TEMPLATE_FILE = os.path.join(UQ_DIR, "failure_predictor_runner.template")
RUNNER_SCRIPT = os.path.join(UQ_DIR, "failure_predictor_runner.py")

# Clean up any previous campaign run so we start fresh
if os.path.exists(CAMPAIGN_WORK_DIR):
    rmtree(CAMPAIGN_WORK_DIR)
os.makedirs(CAMPAIGN_WORK_DIR)
os.makedirs(FIGS_DIR, exist_ok=True)

print(f"[INFO] Campaign work dir: {CAMPAIGN_WORK_DIR}")
print(f"[INFO] Homepot root:      {HOMEPOT_ROOT}")

# ---------------------------------------------------------------------------
# Parameter space
# ---------------------------------------------------------------------------
# All four risk factors fed to FailurePredictor's scoring logic.
# Uniform distributions spanning [0, 1] so we can observe how the score
# responds across the full range of each factor.
#
# Weights and risk bands are read by failure_predictor_runner.py from
# ``failure_prediction`` in ai/config.yaml (the same values FailurePredictor
# uses). Current values / fallbacks:
#   resource_risk: 0.35, error_risk: 0.30, state_risk: 0.20, health_risk: 0.15
#
# Risk levels: low (<=0.2), medium (0.2-0.5), high (0.5-0.8), critical (>0.8)

params = {
    "resource_risk": {"type": "float", "min": 0.0, "max": 1.0, "default": 0.5},
    "error_risk": {"type": "float", "min": 0.0, "max": 1.0, "default": 0.5},
    "state_risk": {"type": "float", "min": 0.0, "max": 1.0, "default": 0.5},
    "health_risk": {"type": "float", "min": 0.0, "max": 1.0, "default": 0.5},
    "outfile": {"type": "string", "default": "output.json"},
}

vary = {
    "resource_risk": cp.Uniform(0.0, 1.0),
    "error_risk": cp.Uniform(0.0, 1.0),
    "state_risk": cp.Uniform(0.0, 1.0),
    "health_risk": cp.Uniform(0.0, 1.0),
}

# ---------------------------------------------------------------------------
# Encoder / Decoder / Execute
# ---------------------------------------------------------------------------
encoder = uq.encoders.GenericEncoder(
    template_fname=TEMPLATE_FILE,
    delimiter="$",
    target_filename="input.json",
)

decoder = uq.decoders.JSONDecoder(
    target_filename="output.json",
    output_columns=["failure_probability", "risk_level"],
)

os.environ.setdefault("HOMEPOT_PATH", HOMEPOT_ROOT)

execute = uq.actions.ExecuteLocal(f"{sys.executable} {RUNNER_SCRIPT}")

actions = uq.actions.Actions(
    uq.actions.CreateRunDirectory(root=CAMPAIGN_WORK_DIR, flatten=True),
    uq.actions.Encode(encoder),
    execute,
    uq.actions.Decode(decoder),
)

# ---------------------------------------------------------------------------
# Campaign
# ---------------------------------------------------------------------------
campaign = uq.Campaign(
    name="failure_predictor_uq",
    params=params,
    actions=actions,
    work_dir=CAMPAIGN_WORK_DIR,
)

# ---------------------------------------------------------------------------
# PCE Sampler (order 2, 4 inputs → 3^4 = 81 samples)
# ---------------------------------------------------------------------------
POLY_ORDER = 2

sampler = uq.sampling.PCESampler(vary=vary, polynomial_order=POLY_ORDER)
campaign.set_sampler(sampler)
campaign.draw_samples()

n_samples = campaign.get_active_sampler().n_samples
print(f"[INFO] PCE order {POLY_ORDER} → {n_samples} samples drawn")

# ---------------------------------------------------------------------------
# Execute & collate
# ---------------------------------------------------------------------------
print("[INFO] Running model evaluations ...")
campaign.execute().collate()
print("[INFO] All samples complete.")

# ---------------------------------------------------------------------------
# PCE Analysis
# ---------------------------------------------------------------------------
analysis = uq.analysis.PCEAnalysis(
    sampler=sampler,
    qoi_cols=["failure_probability", "risk_level"],
)
campaign.apply_analysis(analysis)
results = campaign.get_last_analysis()
save_results_json(
    results,
    qoi_cols=["failure_probability", "risk_level"],
    output_path=os.path.join(UQ_DIR, "results.json"),
)

# ---------------------------------------------------------------------------
# Print results
# ---------------------------------------------------------------------------
print("\n" + "=" * 60)
print("FAILURE PROBABILITY — statistical summary")
print("=" * 60)
for stat in ("mean", "std", "10%", "90%"):
    val = results.describe("failure_probability", stat)
    val = float(np.atleast_1d(val).flat[0])
    print(f"  {stat:<8} {val:.4f}")

print("\n" + "=" * 60)
print("FIRST-ORDER SOBOL INDICES  (fraction of variance explained)")
print("=" * 60)
sobols = results.sobols_first("failure_probability")
sobols_scalar = {k: float(np.atleast_1d(v).flat[0]) for k, v in sobols.items()}
for param, idx in sorted(sobols_scalar.items(), key=lambda x: -x[1]):
    bar = "#" * int(round(idx * 40))
    print(f"  {param:<20} {idx:.4f}  {bar}")

print("\nNOTE: dominant parameters (high Sobol index) are the primary")
print("drivers of failure prediction uncertainty.")

# ---------------------------------------------------------------------------
# Plot (optional — skip gracefully if matplotlib not available)
# ---------------------------------------------------------------------------
try:
    import matplotlib.pyplot as plt

    def _label(param: str) -> str:
        words = param.replace("_", " ").split()
        words[0] = words[0].capitalize()
        return " ".join(words)

    # 1. Sobol bar chart
    fig, ax = plt.subplots(figsize=(8, 4))
    params_sorted = sorted(sobols_scalar.items(), key=lambda x: x[1])
    names = [_label(p) for p, _ in params_sorted]
    vals = [v for _, v in params_sorted]
    ax.barh(names, vals, color="steelblue")
    ax.set_xlabel("First-order Sobol index")
    ax.set_title(
        "Failure probability: Sobol sensitivity indices (PCE order {})".format(
            POLY_ORDER
        )
    )
    plt.tight_layout()
    sobol_png = os.path.join(FIGS_DIR, "sobol_failure_probability.png")
    plt.savefig(sobol_png, dpi=150)
    print(f"\n[INFO] Sobol plot saved → {sobol_png}")

    # 2. Output histogram
    df = campaign.get_collation_result()
    fig2, ax2 = plt.subplots(figsize=(7, 4))
    ax2.hist(df["failure_probability"], bins=30, color="steelblue", edgecolor="white")
    ax2.set_xlabel("Failure probability")
    ax2.set_ylabel("Count")
    ax2.set_title("Distribution of failure probabilities across PCE sample space")
    plt.tight_layout()
    hist_png = os.path.join(FIGS_DIR, "hist_failure_probability.png")
    plt.savefig(hist_png, dpi=150)
    print(f"[INFO] Histogram saved  → {hist_png}")

    plt.close("all")

except ImportError:
    print("\n[INFO] matplotlib not found — skipping plots.")
    print("       Install with:  pip install matplotlib")

# Clean up campaign working directory to save disk space.
# Set KEEP_CAMPAIGN=1 to retain the campaign DB for debugging/re-analysis.
if os.environ.get("KEEP_CAMPAIGN") != "1" and os.path.exists(CAMPAIGN_WORK_DIR):
    rmtree(CAMPAIGN_WORK_DIR)
    print(f"[INFO] Cleaned up {CAMPAIGN_WORK_DIR}")
else:
    print(f"[INFO] Campaign retained at {CAMPAIGN_WORK_DIR}")
