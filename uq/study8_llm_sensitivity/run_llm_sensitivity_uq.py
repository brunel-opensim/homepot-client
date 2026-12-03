"""EasyVVUQ campaign: Sobol sensitivity analysis of LLM inference parameters.

This script runs a UQ study on the HOMEPOT LLM inference pipeline (Stage 2).
It uses a simulated LLM model (no real LLM calls) to quantify how LLM
parameters affect response latency and token count.

  * Input parameters:  5 LLM parameters (Uniform distributions)
  * Model:             Simplified LLM inference model (pure Python)
  * QoIs:              response_latency_s, token_count, response_length_chars,
                       prompt_eval_time_s, generation_time_s
  * Analysis:          Polynomial Chaos Expansion (order 2), Sobol indices

The LLM pipeline (ai/agent.py, ai/llm.py) generates responses from context.
Key parameters (from ai/config.yaml):
  - temperature: 0.7 (randomness)
  - num_predict: 120 (output token cap)
  - context_length: ~1000 chars (from Study 7)
  - prompt_eval_rate: tok/s (provider-dependent, see STUDY8_PROVIDER below)
  - generation_rate: tok/s (provider-dependent, see STUDY8_PROVIDER below)

The inference-rate ranges are provider-dependent. Set STUDY8_PROVIDER=anthropic
(or openai) to simulate a fast cloud provider instead of slow local
Ollama/llama3.2 CPU rates (the default). Typical Ollama CPU latency is ~38s
for a 120-token answer; Anthropic/OpenAI are ~5-10x faster.

Prerequisites
-------------
1. Install EasyVVUQ in editable mode into the homepot venv (one-time setup):
       cd homepot-client
       .venv/bin/pip install -e /path/to/EasyVVUQ

2. HOMEPOT_PATH (optional) — defaults to the homepot-client root detected
   from this script's location.

Run
---
    # From the homepot-client root:
    .venv/bin/python uq/study8_llm_sensitivity/run_llm_sensitivity_uq.py

Results are printed to stdout and (if matplotlib is available) saved as PNG
files inside uq/study8_llm_sensitivity/figs/.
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
CAMPAIGN_WORK_DIR = os.path.join(UQ_DIR, "campaign_llm_sensitivity")
FIGS_DIR = os.path.join(UQ_DIR, "figs")
TEMPLATE_FILE = os.path.join(UQ_DIR, "llm_sensitivity_runner.template")
RUNNER_SCRIPT = os.path.join(UQ_DIR, "llm_sensitivity_runner.py")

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
# Five LLM parameters that control response latency and token count.
#
# temperature: 0.0-1.0 (randomness).  Default 0.7.
# num_predict: 50-500 (output token cap).  Default 120.
# context_length: 500-3000 (input context chars).  Default 1000.
# prompt_eval_rate / generation_rate: tok/s ranges for the simulated LLM.
#
# The two inference-rate parameters are provider-dependent. Select a provider
# with STUDY8_PROVIDER (ollama | openai | anthropic) rather than assuming slow
# local Ollama/llama3.2 CPU rates. Provider-typical ranges:
#
#   ollama    (llama3.2 on CPU):  prompt eval ~10-60 tok/s,  generation ~2-10 tok/s
#   openai    (gpt-4o):           prompt eval ~100-300 tok/s, generation ~40-100 tok/s
#   anthropic (claude-haiku):     prompt eval ~100-300 tok/s, generation ~40-100 tok/s

PROVIDER_RATES = {
    "ollama": {"prompt_eval": (10.0, 60.0), "generation": (2.0, 10.0)},
    "openai": {"prompt_eval": (100.0, 300.0), "generation": (40.0, 100.0)},
    "anthropic": {"prompt_eval": (100.0, 300.0), "generation": (40.0, 100.0)},
}

LLM_PROVIDER = os.environ.get("STUDY8_PROVIDER", "ollama").lower()
if LLM_PROVIDER not in PROVIDER_RATES:
    raise ValueError(
        f"Unknown STUDY8_PROVIDER '{LLM_PROVIDER}'. "
        f"Choose from {sorted(PROVIDER_RATES)}."
    )
_rates = PROVIDER_RATES[LLM_PROVIDER]
print(
    f"[INFO] Simulating LLM provider: {LLM_PROVIDER} "
    f"(prompt_eval {_rates['prompt_eval']} tok/s, "
    f"generation {_rates['generation']} tok/s)"
)

params = {
    "temperature": {"type": "float", "min": 0.0, "max": 1.0, "default": 0.7},
    "num_predict": {"type": "float", "min": 50.0, "max": 500.0, "default": 120.0},
    "context_length": {"type": "float", "min": 500.0, "max": 3000.0, "default": 1000.0},
    "prompt_eval_rate": {
        "type": "float",
        "min": _rates["prompt_eval"][0],
        "max": _rates["prompt_eval"][1],
        "default": (_rates["prompt_eval"][0] + _rates["prompt_eval"][1]) / 2.0,
    },
    "generation_rate": {
        "type": "float",
        "min": _rates["generation"][0],
        "max": _rates["generation"][1],
        "default": (_rates["generation"][0] + _rates["generation"][1]) / 2.0,
    },
    "outfile": {"type": "string", "default": "output.json"},
}

vary = {
    "temperature": cp.Uniform(0.0, 1.0),
    "num_predict": cp.Uniform(50.0, 500.0),
    "context_length": cp.Uniform(500.0, 3000.0),
    "prompt_eval_rate": cp.Uniform(*_rates["prompt_eval"]),
    "generation_rate": cp.Uniform(*_rates["generation"]),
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
        "response_latency_s",
        "token_count",
        "response_length_chars",
        "prompt_eval_time_s",
        "generation_time_s",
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
    name="llm_sensitivity_uq",
    params=params,
    actions=actions,
    work_dir=CAMPAIGN_WORK_DIR,
)

# ---------------------------------------------------------------------------
# PCE Sampler (order 2, 5 inputs → 3^5 = 243 samples)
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
        "response_latency_s",
        "token_count",
        "response_length_chars",
        "prompt_eval_time_s",
        "generation_time_s",
    ],
)
campaign.apply_analysis(analysis)
results = campaign.get_last_analysis()
save_results_json(
    results,
    qoi_cols=[
        "response_latency_s",
        "token_count",
        "response_length_chars",
        "prompt_eval_time_s",
        "generation_time_s",
    ],
    output_path=os.path.join(UQ_DIR, "results.json"),
    metadata={"provider": LLM_PROVIDER},
)

# ---------------------------------------------------------------------------
# Print results
# ---------------------------------------------------------------------------
for qoi in [
    "response_latency_s",
    "token_count",
    "response_length_chars",
    "prompt_eval_time_s",
    "generation_time_s",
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
print("drivers of LLM response latency and token count.")

# ---------------------------------------------------------------------------
# Plot (optional — skip gracefully if matplotlib not available)
# ---------------------------------------------------------------------------
try:
    import matplotlib.pyplot as plt

    def _label(param: str) -> str:
        words = param.replace("_", " ").split()
        words[0] = words[0].capitalize()
        return " ".join(words)

    # 1. Sobol bar chart for response_latency_s
    fig, ax = plt.subplots(figsize=(8, 4))
    sobols_rl = results.sobols_first("response_latency_s")
    sobols_scalar_rl = {
        k: float(np.atleast_1d(v).flat[0]) for k, v in sobols_rl.items()
    }
    params_sorted = sorted(sobols_scalar_rl.items(), key=lambda x: x[1])
    names = [_label(p) for p, _ in params_sorted]
    vals = [v for _, v in params_sorted]
    ax.barh(names, vals, color="steelblue")
    ax.set_xlabel("First-order Sobol index")
    ax.set_title(
        "Response latency: Sobol sensitivity indices (PCE order {})".format(POLY_ORDER)
    )
    plt.tight_layout()
    sobol_png = os.path.join(FIGS_DIR, "sobol_response_latency.png")
    plt.savefig(sobol_png, dpi=150)
    print(f"\n[INFO] Sobol plot saved → {sobol_png}")

    # 2. Output histogram
    df = campaign.get_collation_result()
    fig2, ax2 = plt.subplots(figsize=(7, 4))
    ax2.hist(df["response_latency_s"], bins=30, color="steelblue", edgecolor="white")
    ax2.set_xlabel("Response latency (s)")
    ax2.set_ylabel("Count")
    ax2.set_title("Distribution of response latencies across PCE sample space")
    plt.tight_layout()
    hist_png = os.path.join(FIGS_DIR, "hist_response_latency.png")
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
