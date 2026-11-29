"""EasyVVUQ campaign: Sobol sensitivity analysis of context budget parameters.

This script runs a UQ study on the HOMEPOT context-building pipeline (Stage 1:
heuristic).  The LLM (Stage 2) is replaced by a mock so the QoIs isolate the
effect of context parameters on the deterministic stages.

  * Input parameters:  4 context parameters (Uniform distributions)
  * Model:             Simplified context-building model (pure Python)
  * QoIs:              context_length (chars), context_build_ms, chunks_retrieved,
                       doc_context_chars
  * Analysis:          Polynomial Chaos Expansion (order 2), Sobol indices

The context pipeline (ai/context_builder.py + ai/doc_retriever.py) assembles
enriched diagnostic context from:
  - Doc retrieval (RAG): n_results chunks, each ~chunk_size chars, filtered by
    max_distance (cosine distance cutoff)
  - Memory recall: 3 memories, each ~200 chars
  - Base context: system prompt, device status, etc. (fixed overhead)
  - Context budget: caps total context chars (0 = no cap)

The context_budget caps how much text reaches the LLM.  Too small = missing
information.  Too large = noise and slow prompt evaluation.  This study
quantifies the trade-off.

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
    .venv/bin/python uq/study7_context_budget/run_context_budget_uq.py

Results are printed to stdout and (if matplotlib is available) saved as PNG
files inside uq/study7_context_budget/figs/.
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
    os.path.abspath(os.path.join(UQ_DIR, "..", "..")),
)
CAMPAIGN_WORK_DIR = os.path.join(UQ_DIR, "campaign_context_budget")
FIGS_DIR = os.path.join(UQ_DIR, "figs")
TEMPLATE_FILE = os.path.join(UQ_DIR, "context_budget_runner.template")
RUNNER_SCRIPT = os.path.join(UQ_DIR, "context_budget_runner.py")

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
# Four context parameters that control how much text reaches the LLM.
#
# context_budget: chars of enriched context (0 = no cap).  Default 1000.
#   Range 500-5000 covers tight budgets to generous ones.
# chunk_size: chars per doc chunk.  Default 600.  Range 200-1200.
# n_results: max doc chunks injected per query.  Default 3.  Range 1-8.
# max_distance: cosine distance cutoff (lower = tighter).  Default 0.9.
#   Range 0.5-1.0 covers strict to loose relevance filtering.

params = {
    "context_budget": {"type": "float", "min": 500.0, "max": 5000.0, "default": 1000.0},
    "chunk_size": {"type": "float", "min": 200.0, "max": 1200.0, "default": 600.0},
    "n_results": {"type": "float", "min": 1.0, "max": 8.0, "default": 3.0},
    "max_distance": {"type": "float", "min": 0.5, "max": 1.0, "default": 0.9},
    "outfile": {"type": "string", "default": "output.json"},
}

vary = {
    "context_budget": cp.Uniform(500.0, 5000.0),
    "chunk_size": cp.Uniform(200.0, 1200.0),
    "n_results": cp.Uniform(1.0, 8.0),
    "max_distance": cp.Uniform(0.5, 1.0),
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
    output_columns=[
        "context_length",
        "context_build_ms",
        "chunks_retrieved",
        "doc_context_chars",
    ],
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
    name="context_budget_uq",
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
    qoi_cols=[
        "context_length",
        "context_build_ms",
        "chunks_retrieved",
        "doc_context_chars",
    ],
)
campaign.apply_analysis(analysis)
results = campaign.get_last_analysis()
save_results_json(
    results,
    qoi_cols=[
        "context_length",
        "context_build_ms",
        "chunks_retrieved",
        "doc_context_chars",
    ],
    output_path=os.path.join(UQ_DIR, "results.json"),
)

# ---------------------------------------------------------------------------
# Print results
# ---------------------------------------------------------------------------
for qoi in [
    "context_length",
    "context_build_ms",
    "chunks_retrieved",
    "doc_context_chars",
]:
    print("\n" + "=" * 60)
    print(f"{qoi.upper().replace('_', ' ')} — statistical summary")
    print("=" * 60)
    for stat in ("mean", "std", "10%", "90%"):
        val = results.describe(qoi, stat)
        val = float(np.atleast_1d(val).flat[0])
        print(f"  {stat:<8} {val:.2f}")

    print("\n" + "=" * 60)
    print(f"FIRST-ORDER SOBOL INDICES for {qoi} (fraction of variance explained)")
    print("=" * 60)
    sobols = results.sobols_first(qoi)
    sobols_scalar = {k: float(np.atleast_1d(v).flat[0]) for k, v in sobols.items()}
    for param, idx in sorted(sobols_scalar.items(), key=lambda x: -x[1]):
        bar = "#" * int(round(idx * 40))
        print(f"  {param:<20} {idx:.4f}  {bar}")

print("\nNOTE: dominant parameters (high Sobol index) are the primary")
print("drivers of context size and build latency.")

# ---------------------------------------------------------------------------
# Plot (optional — skip gracefully if matplotlib not available)
# ---------------------------------------------------------------------------
try:
    import matplotlib.pyplot as plt

    def _label(param: str) -> str:
        words = param.replace("_", " ").split()
        words[0] = words[0].capitalize()
        return " ".join(words)

    # 1. Sobol bar chart for context_length
    fig, ax = plt.subplots(figsize=(8, 4))
    sobols_cl = results.sobols_first("context_length")
    sobols_scalar_cl = {
        k: float(np.atleast_1d(v).flat[0]) for k, v in sobols_cl.items()
    }
    params_sorted = sorted(sobols_scalar_cl.items(), key=lambda x: x[1])
    names = [_label(p) for p, _ in params_sorted]
    vals = [v for _, v in params_sorted]
    ax.barh(names, vals, color="steelblue")
    ax.set_xlabel("First-order Sobol index")
    ax.set_title(
        "Context length: Sobol sensitivity indices (PCE order {})".format(POLY_ORDER)
    )
    plt.tight_layout()
    sobol_png = os.path.join(FIGS_DIR, "sobol_context_length.png")
    plt.savefig(sobol_png, dpi=150)
    print(f"\n[INFO] Sobol plot saved → {sobol_png}")

    # 2. Output histogram
    df = campaign.get_collation_result()
    fig2, ax2 = plt.subplots(figsize=(7, 4))
    ax2.hist(df["context_length"], bins=30, color="steelblue", edgecolor="white")
    ax2.set_xlabel("Context length (chars)")
    ax2.set_ylabel("Count")
    ax2.set_title("Distribution of context lengths across PCE sample space")
    plt.tight_layout()
    hist_png = os.path.join(FIGS_DIR, "hist_context_length.png")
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
