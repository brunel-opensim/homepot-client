# Uncertainty Quantification — Overview

This section applies **Verification, Validation and Uncertainty Quantification
(VVUQ)** to the HOMEPOT-Client codebase using
[EasyVVUQ](https://github.com/UCL-CCS/EasyVVUQ).

> **EasyVVUQ is not yet on PyPI.** Clone it from GitHub and install it in editable
> mode into the homepot venv (see [Setup](#setup) below).

---

## Table of Contents

1. [What is UQ and why does it matter here?](#what-is-uq-and-why-does-it-matter-here)
2. [Setup](#setup)
3. [Studies at a glance](#studies-at-a-glance)
4. [Key findings](#key-findings)
5. [Directory structure](#directory-structure)

---

## What is UQ and why does it matter here?

### What is Uncertainty Quantification?

When a software system takes inputs and produces outputs, its behaviour is usually
tested at a small number of fixed, hand-picked input values. That is fine for checking
that specific cases work correctly, but it tells you nothing about how the system
**behaves across the full range of inputs it will realistically encounter in
production**.

**Uncertainty Quantification (UQ)** is the discipline of systematically exploring how
variability (or *uncertainty*) in the inputs of a model propagates through to
variability in the outputs. The key questions UQ answers are:

- **What is the distribution of the output?**  
  If inputs are not fixed but can take a range of values, what range of outputs should
  we expect? What is the most likely output? What are the extremes?

- **Which inputs matter most?**  
  If the output varies a lot, is that because of input A, or input B, or some
  combination? This is called **sensitivity analysis**. It identifies which parameters
  are the critical ones to monitor, control, or measure more precisely.

UQ is established practice in fields such as climate modelling, aerospace engineering,
and medical simulation — wherever decisions depend on computational models and it is
important to understand those models' behaviour under the full range of plausible
conditions, not just specific test cases.

### What is EasyVVUQ?

[EasyVVUQ](https://github.com/UCL-CCS/EasyVVUQ) is a Python library that provides a
simple, structured way to run UQ campaigns on any existing code. It was designed
specifically for cases where you have an existing model (a simulation, a scoring
function, an AI component) and want to understand its behaviour without rewriting it.

EasyVVUQ works by:

1. Generating many carefully-chosen input combinations (a **sample set**).
2. Running your model once for each combination.
3. Collecting all the outputs and performing statistical analysis.

### Why is UQ relevant to HOMEPOT?

HOMEPOT-Client includes an AI layer (`ai/`) that makes automated decisions about
device health and failure risk. Those decisions depend on scoring functions with
**manually chosen weights and thresholds**. Nobody had previously checked:

- Whether the chosen weights actually reflect the intended priorities.
- Whether some metrics are redundant (changing them makes no difference to the score).
- Whether the thresholds in `ai/config.yaml` are where the code actually reads them from.
- Whether realistic production device states (not just the specific test cases)
  produce sensible scores.

UQ provides a principled, quantitative way to answer all of these questions.

---

## Setup

### 1. Clone EasyVVUQ (if you don't already have it)

```bash
git clone https://github.com/UCL-CCS/EasyVVUQ.git /path/to/EasyVVUQ
```

### 2. Install EasyVVUQ in editable mode into the homepot venv

From the `homepot-client` root:

```bash
.venv/bin/pip install -e /path/to/EasyVVUQ
```

This follows the
[official install instructions](https://github.com/UCL-CCS/EasyVVUQ#installation)
and pulls in all required dependencies (chaospy, dill, SQLAlchemy, etc.) into the
existing homepot venv. No separate venv is needed.

> **Why editable (`-e`)?** Changes to the EasyVVUQ source are immediately reflected
> without reinstalling — useful when developing or patching the library.

### 3. Run a study

Each study is self-contained. From the `homepot-client` root:

```bash
# Study 1
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study1_anomaly/run_anomaly_uq.py

# Study 2
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study2_simulator/run_simulator_uq.py

# Study 3
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study3_push/run_push_uq.py

# Study 4
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study4_extended/run_extended_uq.py

# Study 5
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study5_gates/run_gates_uq.py

# Study 6
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study6_failure_predictor/run_failure_predictor_uq.py

# Study 7
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study7_context_budget/run_context_budget_uq.py

# Study 8
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study8_llm_sensitivity/run_llm_sensitivity_uq.py
```

Results are printed to stdout. Plots are saved to the `figs/` subdirectory of each
study, and a machine-readable `results.json` is written to each study directory
(both created at runtime).

---

## Studies at a glance

| # | Study | Model under analysis | Method | Samples | Status |
|---|---|---|---|---|---|
| 1 | [Anomaly Detector Sensitivity](study1-anomaly.md) | `ai/anomaly_detection.py` | PCE order 2, Sobol | 2,187 | Done |
| 2 | [Simulator Scenario Boundary Validation](study2-simulator.md) | `DeviceSimulatorEndpoint._generate_metrics_for_scenario()` | MCSampler / Saltelli, Sobol | 16,200 | Done |
| 3 | [Push Notification Delivery Reliability](study3-push.md) | Push notification delivery model | MCSampler / Saltelli, Sobol | 35,000 + 21,000 | Done |
| 4 | [Extended Anomaly Detector Sensitivity](study4-extended.md) | `ai/anomaly_detection.py` (extended) | MCSampler / Saltelli, Sobol | 19,800 | Done |
| 5 | [Validation Gate B Sensitivity](study5-gates.md) | `ai/gates/gate_b.py` — `DataIntegrityGate.evaluate()` | MCSampler / Saltelli, Sobol | 18,000 | Done |
| 6 | [Failure Predictor Sensitivity](study6-failure-predictor.md) | `ai/failure_predictor.py` — `FailurePredictor.predict_device_failure()` | PCE order 2, Sobol | 81 | Done |
| 7 | [Context Budget Sensitivity](study7-context-budget.md) | `ai/context_builder.py` + `ai/doc_retriever.py` (Stage 1) | PCE order 2, Sobol | 81 | Done |
| 8 | [Real LLM Sensitivity (Phase B)](study8-llm-sensitivity.md) | `ai/agent.py` + `ai/llm.py` (Stage 2) | PCE order 2, Sobol | 243 | Done |
| 9 | [Security Posture Sensitivity](study9-security-posture.md) | `AnomalyDetector` + `ai/anomaly_levels.py`, replayed through agent/scan timing | MCSampler (Latin hypercube) / Saltelli, Sobol | 38 400 | Done |

All eight studies have been executed on the production server and their
`results.json` files generated. See
[Results and Recommendations](results-recommendations.md) for the full Sobol
indices, findings, and recommended parameter changes.

---

## Key findings

| Study | Key Finding |
|-------|-------------|
| 1 (Anomaly) | `consecutive_failures` (0.45) and `error_rate` (0.137) dominate; `network_latency_ms` (0.10) and `flapping_count` (0.07) secondary |
| 2 (Simulator) | `consecutive_failures` dominates `degraded` (0.37) and `high_errors` (0.96); `error_rate` in `low_memory` (1.16) |
| 3 (Push) | `wifi_signal_dbm` (0.66) and `network_latency_ms` (0.32) drive `failure_rate`; `success_rate` is minor (0.09) |
| 4 (Extended) | `error_rate` (low_memory, 1.11) and `consecutive_failures` (high_errors, 0.24) drive; the new device-health signals add no variance (degraded is saturated) |
| 5 (Gate B) | `continuity_gap_seconds` dominates `gappy` (0.93); `freshness_max_age_seconds` dominates `degraded` (0.46) |
| 6 (Failure Predictor) | `resource_risk` dominates (Sobol 0.45), matching the 0.35 weight; weights are well-calibrated |
| 7 (Context Budget) | `context_budget` is binding (0.64 of `context_length`); `n_results` (0.88) and `chunk_size` (0.34) drive retrieval |
| 8 (Real LLM) | `num_predict` (0.55) and `generation_rate` (0.18) dominate latency (Anthropic ~6.6s); `temperature` has zero effect |
| 9 (Security posture) | Live scan never scores disk encryption (17.5% of single-failure devices missed); every Linux device without AV is permanently Level 2; detection time set by `security_interval_seconds` and `persistent_breach_count` |

### Cross-study insights

1. **Cloud providers cut latency ~10×.** Study 8 (Anthropic) shows mean latency 6.6s,
   vs ~70s for the Ollama-CPU baseline. `generation_rate` is the hardware lever.
2. **Context budget is binding.** Study 7 shows `context_budget` has Sobol 0.64 for
   the final context length — the default cap is frequently hit. Raising it increases
   the context (and latency), so it is not a "free" knob.
3. **Failure predictor weights are well-calibrated.** Study 6 confirms the
   hand-tuned weights produce Sobol indices proportional to squared weights.
4. **Network conditions dominate push reliability.** Study 3 shows Wi-Fi signal (0.66)
   and latency (0.32) drive `failure_rate` more than the per-device success rate.
5. **Gate B gap tolerance is the primary data-quality lever.** Study 5 shows
   `continuity_gap_seconds` (gappy, 0.93) and `freshness_max_age_seconds`
   (degraded, 0.46) dominate.

---

## Directory structure

```
uq/
├── common/                              ← shared runner logic for the anomaly studies
│   └── runner.py                        ← run_anomaly(): casting + output writing
├── study1_anomaly/                      ← Study 1: anomaly detector sensitivity (PCE)
│   ├── run_anomaly_uq.py                ← campaign script
│   ├── anomaly_runner.py                ← model wrapper
│   ├── anomaly_runner.template          ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results.json                     ← Sobol indices + statistics
├── study2_simulator/                    ← Study 2: simulator scenario validation (Saltelli)
│   ├── run_simulator_uq.py              ← campaign script
│   ├── anomaly_runner.py                ← model wrapper
│   ├── anomaly_runner.template          ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results_<scenario>.json          ← per-scenario results
├── study3_push/                         ← Study 3: push notification reliability (Saltelli)
│   ├── run_push_uq.py                   ← campaign script
│   ├── push_runner.py                   ← deterministic expected-value runner
│   ├── push_runner.template             ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results_<scenario>.json          ← per-scenario results
├── study4_extended/                     ← Study 4: extended detector sensitivity (Saltelli)
│   ├── run_extended_uq.py               ← campaign script
│   ├── anomaly_runner.py                ← model wrapper
│   ├── anomaly_runner.template          ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results_<scenario>.json          ← per-scenario results
├── study5_gates/                        ← Study 5: Gate B data integrity sensitivity (Saltelli)
│   ├── run_gates_uq.py                  ← campaign script
│   ├── gate_b_runner.py                 ← pure-Python Gate B evaluator
│   ├── gate_b_runner.template           ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results_<scenario>.json          ← per-scenario results
├── study6_failure_predictor/            ← Study 6: failure predictor sensitivity (PCE)
│   ├── run_failure_predictor_uq.py      ← campaign script
│   ├── failure_predictor_runner.py      ← pure-Python failure predictor scorer
│   ├── failure_predictor_runner.template ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results.json                     ← Sobol indices + statistics
├── study7_context_budget/               ← Study 7: context budget sensitivity (PCE)
│   ├── run_context_budget_uq.py         ← campaign script
│   ├── context_budget_runner.py         ← pure-Python context builder model
│   ├── context_budget_runner.template   ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results.json                     ← Sobol indices + statistics
└── study8_llm_sensitivity/              ← Study 8: real LLM sensitivity (PCE)
    ├── run_llm_sensitivity_uq.py        ← campaign script
    ├── llm_sensitivity_runner.py        ← pure-Python LLM inference model
    ├── llm_sensitivity_runner.template  ← EasyVVUQ GenericEncoder template
    ├── figs/                            ← output plots (gitignored)
    └── results.json                     ← Sobol indices + statistics
```
