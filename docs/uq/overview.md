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

# Study 9
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study9_security_posture/run_security_uq.py
```

To run all nine in one go (each study is run in turn and a failure does not stop
the rest), use `python tools/run-uq-studies.py`; see `uq/README.md` for options.

Results are printed to stdout. Plots are saved to the `figs/` subdirectory of each
study, and machine-readable results are written to each study directory
(`results.json` for Studies 1, 6, 7 and 8; `results_<scenario>.json` for Studies 2,
4 and 5; `results_nominal.json` plus `results_<prior>.json` for Study 3; and
`results_baseline.json`, `results_<scenario>.json` and `results_summary.json` for
Study 9). Both are created at runtime and are gitignored.

### Sampling rule

Studies that use `MCSampler` (2, 3, 4, 5 and 9) use `rule="latin_hypercube"` and
`centred_qmc_analysis()` from `uq/common/sobol.py`. EasyVVUQ's `rule="sobol"`
correlates the two halves of the Saltelli sample, and its first-order formula is
wrong when an output's mean is large compared with its spread; both give wrong
indices. See [EasyVVUQ Sampling Methods](easyvvuq-sampling-methods.md). Studies 2,
3, 4, 5 and 9 were re-run with both fixes in December 2026 (#1260). The PCE studies
(1, 6, 7, 8) are not affected.

---

## Studies at a glance

| # | Study | Model under analysis | Method | Samples | Status |
|---|---|---|---|---|---|
| 1 | [Anomaly Detector Sensitivity](study1-anomaly.md) | `ai/anomaly_detection.py` | PCE order 2, Sobol | 2,187 | Done |
| 2 | [Simulator Scenario Boundary Validation](study2-simulator.md) | `DeviceSimulatorEndpoint._generate_metrics_for_scenario()` | MCSampler (Latin hypercube) / Saltelli, Sobol | 16,200 | Done |
| 3 | [Push Notification Delivery Reliability](study3-push.md) | Push notification delivery model | MCSampler (Latin hypercube) / Saltelli, Sobol | 35,000 + 12,000 | Done |
| 4 | [Extended Anomaly Detector Sensitivity](study4-extended.md) | `ai/anomaly_detection.py` (extended) | MCSampler (Latin hypercube) / Saltelli, Sobol | 23,400 | Done |
| 5 | [Validation Gate B Sensitivity](study5-gates.md) | Gate B rules from `ai/gates/gate_b.py` (re-implemented in `gate_b_runner.py`) | MCSampler (Latin hypercube) / Saltelli, Sobol | 18,000 | Done |
| 6 | [Failure Predictor Sensitivity](study6-failure-predictor.md) | `ai/failure_predictor.py` — `FailurePredictor.predict_device_failure()` | PCE order 2, Sobol | 81 | Done |
| 7 | [Context Budget Sensitivity](study7-context-budget.md) | `ai/context_builder.py` + `ai/doc_retriever.py` (Stage 1) | PCE order 2, Sobol | 81 | Done |
| 8 | [Real LLM Sensitivity (Phase B)](study8-llm-sensitivity.md) | `ai/agent.py` + `ai/llm.py` (Stage 2) | PCE order 2, Sobol | 243 | Done |
| 9 | [Security Posture Sensitivity](study9-security-posture.md) | `AnomalyDetector` + `ai/anomaly_levels.py`, replayed through agent/scan timing | MCSampler (Latin hypercube) / Saltelli, Sobol | 38 400 | Done |

All nine studies have been executed and their results files generated. See
[Results and Recommendations](results-recommendations.md) for the full Sobol
indices, findings, and recommended parameter changes.

---

## Key findings

| Study | Key Finding |
|-------|-------------|
| 1 (Anomaly) | `consecutive_failures` (0.45) and `error_rate` (0.137) dominate; `network_latency_ms` (0.10) and `flapping_count` (0.07) secondary |
| 2 (Simulator) | One input decides each stressed scenario: `cpu_percent` in `high_cpu` (0.89; CPU fires but can never alert alone), `error_rate` in `low_memory` (0.90), `consecutive_failures` in `high_errors` (0.96); `degraded` is an interaction of `consecutive_failures` (ST 0.97) and `flapping_count` (ST 0.46) |
| 3 (Push) | `wifi_signal_dbm` (0.62) and `network_latency_ms` (0.32) drive `failure_rate`; `success_rate` is minor (0.08) |
| 4 (Extended) | Same drivers as Study 2: `consecutive_failures` decides `high_errors` (0.99, earlier reported 0.24), `error_rate` `low_memory` (1.06), `cpu_percent` `high_cpu` (0.95); `degraded` is saturated (0.8 in 99.6% of samples), so the new device-health signals cannot be resolved there |
| 5 (Gate B) | `continuity_gap_seconds` alone decides `gappy` (exact 1); `freshness_max_age_seconds` decides most of `degraded` (0.86, exact 0.86), continuity the rest (0.19) |
| 6 (Failure Predictor) | `resource_risk` dominates (Sobol 0.45); each index equals weight²/Σweight², which confirms the code but cannot validate the weights without real failure data |
| 7 (Context Budget) | `context_budget` is binding (0.64 of `context_length`); `n_results` drives retrieval (0.88 of `chunks_retrieved`) and, with `chunk_size`, the raw document context before the cap (0.50 / 0.34) |
| 8 (Real LLM) | `num_predict` (0.55) and `generation_rate` (0.18) dominate latency (Anthropic ~6.6s); `temperature` has zero effect |
| 9 (Security posture) | Live scan never scores disk encryption (17.5% of single-failure devices missed); every Linux device without AV is permanently Level 2; detection time set by `security_interval_seconds` and `persistent_breach_count` |

### Cross-study insights

1. **Two EasyVVUQ settings decide whether Saltelli indices can be trusted.**
   `rule="sobol"` makes the two sample halves correlated, and EasyVVUQ's first-order
   formula is wrong when an output's mean is large compared with its spread. With
   both fixed (#1260), Studies 2, 4 and 5 changed in ways that matter: CPU explains
   all of `high_cpu` (was reported as 0), `consecutive_failures` decides Study 4's
   `high_errors` (was 0.24), and freshness explains 0.86 of Gate B `degraded` (was
   0.46). See [EasyVVUQ Sampling Methods](easyvvuq-sampling-methods.md).
2. **Saturated scenarios hide their drivers.** Study 2/4 `degraded` and `offline`
   sit at the 0.8 score cap almost always, so their first-order indices are small or
   noisy and the total-order indices are large: the score only moves when several
   signals change together. Read ST as well as S1, and use a moderately degraded
   scenario to study device-health signals.
3. **The anomaly detector is a state-change detector.** Studies 1, 2 and 4 agree:
   `consecutive_failures` and `error_rate` decide the score; CPU, memory and disk can
   fire but can never reach the 0.3 alert threshold on their own.
4. **Security posture: forced Level 3 is robust, the gaps are in what is scored.**
   Study 9 shows threats and integrity mismatch always reach Level 3, but disk
   encryption and eight other stored posture signals are never passed to the
   detector by the live scan.
5. **Cloud providers cut latency ~10×.** Study 8 (Anthropic) shows mean latency
   6.6s, vs ~70s for the Ollama-CPU baseline. `generation_rate` (Sobol 0.18) is the
   hardware lever.
6. **Context budget is binding.** Study 7 shows `context_budget` has Sobol 0.64 for
   the final context length; the default cap is frequently hit. Raising it increases
   the context (and prompt size/latency), so it is not a "free" knob.
7. **Network conditions dominate push reliability.** Study 3 shows Wi-Fi signal
   (0.62) and latency (0.32) drive `failure_rate` more than the per-device success
   rate.
8. **Gate B: one threshold per failure mode.** Study 5 shows
   `continuity_gap_seconds` decides gappy data and `freshness_max_age_seconds`
   decides most of degraded data (0.86); the sustained-gap and null-ratio thresholds
   have no effect at the sampled ranges.
9. **Failure predictor: code confirmed, weights not yet validated.** Study 6's
   indices equal weight²/Σweight², as expected for a weighted sum of equal-range
   inputs. That confirms the implementation; checking the weights needs labelled
   failure data from real devices.
10. **All studies use synthetic or assumed inputs.** Every study samples ranges
    chosen by hand (scenario ranges, fleet statistics, posture spreads). Their
    structural findings hold, but any rate (alarm rate, pass rate, missed rate)
    should be re-checked with distributions taken from real device data.

---

## Directory structure

```
uq/
├── common/                              ← shared helpers for the studies
│   ├── runner.py                        ← run_anomaly(): casting + output writing
│   ├── results_export.py                ← save_results_json(): results files
│   ├── reference_sobol.py               ← in-process 20,000-sample reference for Studies 2 and 4
│   └── sobol.py                         ← centred first-order estimator for MCSampler studies
├── study1_anomaly/                      ← Study 1: anomaly detector sensitivity (PCE)
│   ├── run_anomaly_uq.py                ← campaign script
│   ├── anomaly_runner.py                ← model wrapper
│   ├── anomaly_runner.template          ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results.json                     ← Sobol indices + statistics
├── study2_simulator/                    ← Study 2: simulator scenario validation (Saltelli)
│   ├── run_simulator_uq.py              ← campaign script
│   ├── scenarios.py                     ← scenario distributions (shared with reference_sobol.py)
│   ├── anomaly_runner.py                ← model wrapper
│   ├── anomaly_runner.template          ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results_<scenario>.json          ← per-scenario results
├── study3_push/                         ← Study 3: push notification reliability (Saltelli)
│   ├── run_push_uq.py                   ← campaign script
│   ├── push_runner.py                   ← deterministic expected-value runner
│   ├── push_runner.template             ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   ├── results_nominal.json             ← main 5-input campaign
│   └── results_<prior>.json             ← per-prior sensitivity results
├── study4_extended/                     ← Study 4: extended detector sensitivity (Saltelli)
│   ├── run_extended_uq.py               ← campaign script
│   ├── scenarios.py                     ← scenario distributions (shared with reference_sobol.py)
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
├── study8_llm_sensitivity/              ← Study 8: real LLM sensitivity (PCE)
│   ├── run_llm_sensitivity_uq.py        ← campaign script
│   ├── llm_sensitivity_runner.py        ← pure-Python LLM inference model
│   ├── llm_sensitivity_runner.template  ← EasyVVUQ GenericEncoder template
│   ├── figs/                            ← output plots (gitignored)
│   └── results.json                     ← Sobol indices + statistics
└── study9_security_posture/             ← Study 9: security posture sensitivity (Saltelli, LHS)
    ├── run_security_uq.py               ← campaign script (with Ishigami sampler check)
    ├── security_model.py                ← fleet replay through the real detector + level rules
    ├── security_runner.py               ← model wrapper
    ├── security_runner.template         ← EasyVVUQ GenericEncoder template
    ├── figs/                            ← output plots (gitignored)
    ├── results_baseline.json            ← baseline fleet statistics
    ├── results_<scenario>.json          ← per-scenario results
    └── results_summary.json             ← all scenarios in one file
```
