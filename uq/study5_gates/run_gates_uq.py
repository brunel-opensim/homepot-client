"""Study 5: Validation Gate B sensitivity (EasyVVUQ MCSampler / QMCAnalysis).

For each of six data-quality scenarios (healthy, stale, gappy, incomplete,
invalid, degraded), an EasyVVUQ campaign is run with the Saltelli-plan
``MCSampler``.  ``QMCAnalysis`` then computes:

  - Mean, std, and percentiles of the gate pass rate and composite score.
  - **First- and total-order Sobol sensitivity indices** — which threshold
    drives gate outcomes most within each scenario?
  - Bootstrap confidence intervals on the Sobol estimates.

Sampling plan
-------------
``MCSampler`` uses a Saltelli plan: total samples per scenario is
``N_MC_PER_SCENARIO × (n_params + 2) = N_MC_PER_SCENARIO × 6``.  With
``N_MC_PER_SCENARIO = 500`` each scenario gets **3 000 samples**.  Six
scenarios → **18 000 model evaluations** total.

The gate model (``gate_b_runner.py``) is a pure-Python reimplementation of
Gate B's core logic (connectivity, completeness, freshness, continuity, gap
checks, validity).  It takes the four tunable thresholds plus a fixed scenario
label and returns ``gate_passed`` (binary), ``composite_score`` (0-1), and
``trust_score`` (0-1, capped by Mode 2's 0.5 ceiling).

Run
---
    # From the homepot-client root:
    HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study5_gates/run_gates_uq.py

Output is printed to stdout.  Plots are saved to
``uq/study5_gates/figs/``.  Campaign working directories are removed
automatically after each scenario's analysis completes.
"""

from concurrent.futures import ThreadPoolExecutor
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
from uq.common.sobol import centred_qmc_analysis  # noqa: E402

STUDY_DIR = os.path.dirname(os.path.abspath(__file__))
HOMEPOT_ROOT = os.environ.get(
    "HOMEPOT_PATH",
    os.path.abspath(os.path.join(STUDY_DIR, "../..")),
)
FIGS_DIR = os.path.join(STUDY_DIR, "figs")
RUNNER_SCRIPT = os.path.join(STUDY_DIR, "gate_b_runner.py")
TEMPLATE_FILE = os.path.join(STUDY_DIR, "gate_b_runner.template")
os.makedirs(FIGS_DIR, exist_ok=True)

os.environ.setdefault("HOMEPOT_PATH", HOMEPOT_ROOT)

print(f"[INFO] Homepot root:   {HOMEPOT_ROOT}")
print(f"[INFO] Runner:         {RUNNER_SCRIPT}")

# ---------------------------------------------------------------------------
# EasyVVUQ parameter declarations
# ---------------------------------------------------------------------------
params: dict[str, dict[str, str | float]] = {
    "freshness_max_age_seconds": {
        "type": "float",
        "min": 60.0,
        "max": 600.0,
        "default": 300.0,
    },
    "continuity_gap_seconds": {
        "type": "float",
        "min": 60.0,
        "max": 3600.0,
        "default": 1800.0,
    },
    "sustained_gap_seconds": {
        "type": "float",
        "min": 300.0,
        "max": 7200.0,
        "default": 3600.0,
    },
    "completeness_max_null_ratio": {
        "type": "float",
        "min": 0.0,
        "max": 0.1,
        "default": 0.01,
    },
    "telemetry_checks": {"type": "string", "default": "true"},
    "connectivity_required": {"type": "string", "default": "true"},
    "scenario": {"type": "string", "default": "healthy"},
    "outfile": {"type": "string", "default": "output.json"},
}

# ---------------------------------------------------------------------------
# Scenario definitions — each scenario fixes the synthetic fleet data quality.
# The four thresholds are varied within each scenario's campaign.
# ---------------------------------------------------------------------------
SCENARIOS = [
    "healthy",
    "stale",
    "gappy",
    "incomplete",
    "invalid",
    "degraded",
]

# Same vary dict for all scenarios (thresholds don't change per scenario;
# only the synthetic fleet data does, encoded via the 'scenario' param).
vary = {
    "freshness_max_age_seconds": cp.Uniform(60.0, 600.0),
    "continuity_gap_seconds": cp.Uniform(60.0, 3600.0),
    "sustained_gap_seconds": cp.Uniform(300.0, 7200.0),
    "completeness_max_null_ratio": cp.Uniform(0.0, 0.1),
}

SCENARIO_ORDER = SCENARIOS

ALERT_THRESHOLD = 0.5  # gate_passed == 1.0 means pass; < 1.0 means fail

# ---------------------------------------------------------------------------
# Saltelli plan size
# n_params = 4  →  MCSampler total = N_MC * (n_params + 2) = N_MC * 6
# ---------------------------------------------------------------------------
N_MC_PER_SCENARIO = int(os.environ.get("STUDY5_N_MC", "500"))

# ---------------------------------------------------------------------------
# Shared EasyVVUQ encoder / decoder
# ---------------------------------------------------------------------------
encoder = uq.encoders.GenericEncoder(
    template_fname=TEMPLATE_FILE,
    delimiter="$",
    target_filename="input.json",
)
decoder = uq.decoders.JSONDecoder(
    target_filename="output.json",
    output_columns=["gate_passed", "composite_score", "trust_score"],
)

# ---------------------------------------------------------------------------
# Paths (defined after encoder/decoder to keep template_fname valid)
# ---------------------------------------------------------------------------
CAMPAIGN_WORK_DIR = os.path.join(STUDY_DIR, "campaign_gates")
FIGS_DIR = os.path.join(STUDY_DIR, "figs")
TEMPLATE_FILE = os.path.join(STUDY_DIR, "gate_b_runner.template")
RUNNER_SCRIPT = os.path.join(STUDY_DIR, "gate_b_runner.py")
os.makedirs(FIGS_DIR, exist_ok=True)

os.environ.setdefault("HOMEPOT_PATH", HOMEPOT_ROOT)

# Re-define encoder/decoder now that paths are set
encoder = uq.encoders.GenericEncoder(
    template_fname=TEMPLATE_FILE,
    delimiter="$",
    target_filename="input.json",
)
decoder = uq.decoders.JSONDecoder(
    target_filename="output.json",
    output_columns=["gate_passed", "composite_score", "trust_score"],
)

execute = uq.actions.ExecuteLocal(f"{sys.executable} {RUNNER_SCRIPT}")
actions = uq.actions.Actions(
    uq.actions.CreateRunDirectory(root=CAMPAIGN_WORK_DIR, flatten=True),
    uq.actions.Encode(encoder),
    execute,
    uq.actions.Decode(decoder),
)

print(f"[INFO] Homepot root:   {HOMEPOT_ROOT}")
print(f"[INFO] Runner:         {RUNNER_SCRIPT}")

# ---------------------------------------------------------------------------
# Run one EasyVVUQ campaign per scenario
# ---------------------------------------------------------------------------
scenario_results: dict[str, dict] = {}

for scenario_name in SCENARIO_ORDER:
    work_dir = os.path.join(STUDY_DIR, f"campaign_{scenario_name}")
    if os.path.exists(work_dir):
        rmtree(work_dir)
    os.makedirs(work_dir)

    execute = uq.actions.ExecuteLocal(f"{sys.executable} {RUNNER_SCRIPT}")
    actions = uq.actions.Actions(
        uq.actions.CreateRunDirectory(root=work_dir, flatten=True),
        uq.actions.Encode(encoder),
        execute,
        uq.actions.Decode(decoder),
    )

    # Encode the scenario into the fixed 'scenario' param for THIS campaign.
    # The shared `params` dict is shallow-copied per iteration so the previous
    # scenario's value cannot leak into the next campaign.
    scenario_params = {key: dict(value) for key, value in params.items()}
    scenario_params["scenario"]["default"] = scenario_name

    campaign = uq.Campaign(
        name=f"gates5_{scenario_name}",
        params=scenario_params,
        actions=actions,
        work_dir=work_dir,
    )

    sampler = uq.sampling.MCSampler(
        vary=vary,
        n_mc_samples=N_MC_PER_SCENARIO,
        rule="latin_hypercube",
        seed=42,
    )
    campaign.set_sampler(sampler)
    campaign.draw_samples()

    n_saltelli = N_MC_PER_SCENARIO * (len(vary) + 2)
    print(
        f"[INFO] Scenario '{scenario_name}': {n_saltelli} Saltelli samples "
        f"(N_MC={N_MC_PER_SCENARIO})"
    )

    with ThreadPoolExecutor(max_workers=4) as pool:
        campaign.execute(pool=pool).collate()

    analysis = centred_qmc_analysis(
        sampler=sampler,
        qoi_cols=["gate_passed", "composite_score", "trust_score"],
    )
    campaign.apply_analysis(analysis)
    res = campaign.get_last_analysis()

    df = campaign.get_collation_result()
    scores = df["composite_score"].values.astype(float).flatten()
    gate_pass = df["gate_passed"].values.astype(float).flatten()

    sobols_first = {
        k: float(np.atleast_1d(v).flat[0])
        for k, v in res.sobols_first("composite_score").items()
    }
    sobols_first_ci: dict[str, tuple[float, float]] = {}
    for param_name in sobols_first:
        try:
            ci_low, ci_high = res._get_sobols_first_conf("composite_score", param_name)
            sobols_first_ci[param_name] = (
                float(np.atleast_1d(ci_low).flat[0]),
                float(np.atleast_1d(ci_high).flat[0]),
            )
        except Exception:
            sobols_first_ci[param_name] = (float("nan"), float("nan"))

    scenario_results[scenario_name] = {
        "analysis": res,
        "scores": scores,
        "gate_pass": gate_pass,
        "sobols": sobols_first,
        "sobols_ci": sobols_first_ci,
    }
    save_results_json(
        res,
        qoi_cols=["gate_passed", "composite_score", "trust_score"],
        output_path=os.path.join(STUDY_DIR, f"results_{scenario_name}.json"),
    )

    if os.environ.get("KEEP_CAMPAIGN") != "1":
        rmtree(work_dir)
        print(f"       [INFO] Cleaned up {work_dir}")
    else:
        print(f"       [INFO] Campaign retained at {work_dir}")
    pass_rate = 100.0 * gate_pass.mean()
    print(
        f"       pass_rate={pass_rate:.1f}%  mean_composite={scores.mean():.3f}  "
        f"std={scores.std():.3f}"
    )

# ---------------------------------------------------------------------------
# Print results — statistical summary
# ---------------------------------------------------------------------------
print("\n" + "=" * 80)
print("GATE B PASS RATES BY SCENARIO  (EasyVVUQ MCSampler / QMCAnalysis)")
print("=" * 80)
print(
    f"  N_MC={N_MC_PER_SCENARIO} per scenario → {N_MC_PER_SCENARIO * 6} Saltelli samples each\n"
)
print(
    f"{'Scenario':<16} {'Pass rate':>10} {'Mean comp':>11} {'Std':>7} "
    f"{'P10':>7} {'P90':>7}"
)
print("-" * 80)

for name in SCENARIO_ORDER:
    res = scenario_results[name]["analysis"]
    sc = scenario_results[name]["scores"]
    gp = scenario_results[name]["gate_pass"]
    mean = float(np.atleast_1d(res.describe("composite_score", "mean")).flat[0])
    std = float(np.atleast_1d(res.describe("composite_score", "std")).flat[0])
    p10 = float(np.atleast_1d(res.describe("composite_score", "10%")).flat[0])
    p90 = float(np.atleast_1d(res.describe("composite_score", "90%")).flat[0])
    pass_rate = 100.0 * gp.mean()
    print(
        f"{name:<16} {pass_rate:9.1f}% {mean:11.3f} {std:7.3f} "
        f"{p10:7.3f} {p90:7.3f}"
    )

# ---------------------------------------------------------------------------
# Print Sobol indices
# ---------------------------------------------------------------------------
PARAM_LABELS = {
    "freshness_max_age_seconds": "freshness",
    "continuity_gap_seconds": "continuity",
    "sustained_gap_seconds": "sustained",
    "completeness_max_null_ratio": "null ratio",
}
PARAM_ORDER = [
    "freshness_max_age_seconds",
    "continuity_gap_seconds",
    "sustained_gap_seconds",
    "completeness_max_null_ratio",
]

print("\n" + "=" * 80)
print("FIRST-ORDER SOBOL INDICES PER SCENARIO  (value [95% bootstrap CI])")
print("=" * 80)
for name in SCENARIO_ORDER:
    s = scenario_results[name]["sobols"]
    s_ci = scenario_results[name]["sobols_ci"]
    print(f"\n{name}:")
    for p in PARAM_ORDER:
        val = s.get(p, 0.0)
        lo, hi = s_ci.get(p, (float("nan"), float("nan")))
        print(f"  - {PARAM_LABELS[p]:<12} {val:8.4f} [{lo:8.4f}, {hi:8.4f}]")

print()
print("NOTE: Sobol indices show which threshold drives gate outcomes most")
print("      within each data-quality scenario.  A near-zero index means")
print("      that threshold does not affect the gate for that data quality.")

# ---------------------------------------------------------------------------
# Plots
# ---------------------------------------------------------------------------
try:
    import matplotlib.pyplot as plt

    SCENARIO_LABELS = {
        "healthy": "Healthy",
        "stale": "Stale",
        "gappy": "Gappy",
        "incomplete": "Incomplete",
        "invalid": "Invalid",
        "degraded": "Degraded",
    }
    COLORS = {
        "healthy": "#2196F3",
        "stale": "#FF9800",
        "gappy": "#9C27B0",
        "incomplete": "#F44336",
        "invalid": "#795548",
        "degraded": "#212121",
    }

    # 1. Pass rate bar chart
    fig, ax = plt.subplots(figsize=(10, 5))
    pass_rates = [
        100.0 * scenario_results[s]["gate_pass"].mean() for s in SCENARIO_ORDER
    ]
    labels = [SCENARIO_LABELS[s] for s in SCENARIO_ORDER]
    colors = [COLORS[s] for s in SCENARIO_ORDER]
    ax.bar(labels, pass_rates, color=colors, width=0.6)
    ax.set_ylabel("Gate pass rate (%)")
    ax.set_title(
        f"Gate B pass rate by data-quality scenario  "
        f"(EasyVVUQ MCSampler, {N_MC_PER_SCENARIO * 6:,} Saltelli samples each)"
    )
    ax.set_ylim(0, 110)
    for i, pr in enumerate(pass_rates):
        ax.text(i, pr + 2, f"{pr:.1f}%", ha="center", va="bottom", fontsize=9)
    plt.xticks(rotation=15, ha="right")
    plt.tight_layout()
    pass_png = os.path.join(FIGS_DIR, "gate_pass_rate.png")
    plt.savefig(pass_png, dpi=150)
    print(f"\n[INFO] Pass rate chart saved     → {pass_png}")

    # 2. Sobol heatmap — which threshold drives variance in each scenario?
    sobol_matrix = np.array(
        [
            [scenario_results[s]["sobols"].get(p, 0.0) for p in PARAM_ORDER]
            for s in SCENARIO_ORDER
        ]
    )
    fig2, ax2 = plt.subplots(figsize=(8, 4))
    im = ax2.imshow(sobol_matrix, aspect="auto", cmap="YlOrRd", vmin=0, vmax=1.0)
    ax2.set_xticks(range(len(PARAM_ORDER)))
    ax2.set_xticklabels(
        [PARAM_LABELS[p] for p in PARAM_ORDER], rotation=30, ha="right", fontsize=9
    )
    ax2.set_yticks(range(len(SCENARIO_ORDER)))
    ax2.set_yticklabels(labels, fontsize=9)
    ax2.set_title(
        "First-order Sobol indices — Gate B threshold sensitivity by scenario"
    )
    for i in range(len(SCENARIO_ORDER)):
        for j in range(len(PARAM_ORDER)):
            val = sobol_matrix[i, j]
            ax2.text(
                j,
                i,
                f"{val:.2f}",
                ha="center",
                va="center",
                fontsize=8,
                color="white" if val > 0.5 else "black",
            )
    plt.colorbar(im, ax=ax2, label="First-order Sobol index")
    plt.tight_layout()
    sobol_png = os.path.join(FIGS_DIR, "sobol_gate_thresholds.png")
    plt.savefig(sobol_png, dpi=150)
    print(f"[INFO] Sobol heatmap saved       → {sobol_png}")

    plt.close("all")

except ImportError:
    print("\n[INFO] matplotlib not found — skipping plots.")
    print("       Install with:  pip install matplotlib")
