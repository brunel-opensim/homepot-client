# HOMEPOT-Client: VVUQ Overview

This directory applies **Verification, Validation and Uncertainty Quantification
(VVUQ)** to the HOMEPOT-Client codebase using
[EasyVVUQ](https://github.com/UCL-CCS/EasyVVUQ).

> **EasyVVUQ is not yet on PyPI.** Clone it from GitHub and install it in editable
> mode into the homepot venv (see [Setup](#setup) below).

---

## Table of Contents

1. [What is UQ and why does it matter here?](#what-is-uq-and-why-does-it-matter-here)
2. [Setup](#setup)
3. [Studies at a glance](#studies-at-a-glance)
4. [Directory structure](#directory-structure)

---

## Quick Start (server — no installation needed)

EasyVVUQ is **already installed** on the production server under
`/home/demouser/easyvvuq/.venv`.  If you have SSH access, you can run any
study immediately without installing anything:

```bash
# SSH into the server
ssh demouser@homepot.cabera.com

# Run a study (e.g. Study 1)
cd /var/www/homepot.cabera.com
HOMEPOT_PATH=/var/www/homepot.cabera.com \
MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python \
  uq/study1_anomaly/run_anomaly_uq.py
```

> **Important:** Always use the EasyVVUQ venv Python
> (`/home/demouser/easyvvuq/.venv/bin/python`), NOT the homepot `.venv/bin/python`.
> The homepot venv does not have `chaospy` or `easyvvuq` installed.
> The `run-uq-studies.py` helper handles this automatically.


Or use the helper script:

```bash
ssh demouser@homepot.cabera.com
cd /var/www/homepot.cabera.com
EASYVVUQ_DIR=/home/demouser/easyvvuq scripts/run-uq-study.sh study1_anomaly
```

Available studies: `study1_anomaly`, `study2_simulator`, `study3_push`,
`study4_extended`, `study5_gates`, `study6_failure_predictor`,
`study7_context_budget`, `study8_llm_sensitivity`, `study9_security_posture`.

### Run all studies at once

Use the `run-uq-studies.py` helper to run all studies sequentially.  Errors
in one study do not interrupt the pipeline:

```bash
ssh demouser@homepot.cabera.com
cd /var/www/homepot.cabera.com
EASYVVUQ_DIR=/home/demouser/easyvvuq \
  /home/demouser/easyvvuq/.venv/bin/python \
  tools/run-uq-studies.py
```

Run specific studies:

```bash
EASYVVUQ_DIR=/home/demouser/easyvvuq \
  /home/demouser/easyvvuq/.venv/bin/python \
  tools/run-uq-studies.py --studies 6 7 8
```

Run remotely from your workstation (no SSH needed):

```bash
python tools/run-uq-studies.py --remote demouser --studies 6 7 8
```

To target a fast LLM provider and raise the Saltelli sample counts for a full
re-run, set the study env vars (see [Study-specific environment
variables](#study-specific-environment-variables) below):

```bash
STUDY8_PROVIDER=anthropic \
STUDY2_N_MC=1000 STUDY3_N_MC=10000 STUDY4_N_MC=1000 STUDY5_N_MC=1000 \
EASYVVUQ_DIR=/home/demouser/easyvvuq \
  /home/demouser/easyvvuq/.venv/bin/python tools/run-uq-studies.py --timeout 7200
```

Results are printed to stdout and plots are saved to `uq/<study>/figs/`.
Use `--output results.json` to save a JSON summary.

### Study-specific environment variables

The Saltelli studies (2, 3, 4, 5) accept an `N_MC` override to raise (or lower)
the per-scenario sample count — useful for cleaning up noisy Sobol estimates or
for a quick smoke test:

| Study | Env var | Default |
|---|---|---|
| 2 (Simulator) | `STUDY2_N_MC` | 300 |
| 3 (Push) | `STUDY3_N_MC` | 5000 |
| 4 (Extended) | `STUDY4_N_MC` | 300 |
| 5 (Gates) | `STUDY5_N_MC` | 500 |
| 9 (Security posture) | `STUDY9_N_MC` | 512 |

Study 8 selects a simulated LLM provider via `STUDY8_PROVIDER` (`ollama` default,
`openai`, or `anthropic`) to avoid assuming slow local llama3.2 CPU rates. These
are forwarded on `--remote` runs automatically.

> **For local development or a fresh server**, see the [Setup](#setup) section
> below for full installation instructions.

### Generated artifacts

Running a study produces two kinds of output (both gitignored):

- **`figs/*.png`** — Sobol bar charts, histograms, heatmaps, and violin plots.
- **`results.json`** — machine-readable Sobol indices and statistics.

These are **not committed to the repository**. Run the studies to generate them.
See the [Key Findings](#key-findings-from-server-runs) section for the expected
Sobol indices from the first server run.

### Running locally

If you have EasyVVUQ installed locally (e.g. at `/Users/you/Workspace/easyvvuq`),
use the `--easyvvuq-dir` flag:

```bash
cd /path/to/homepot-client
python tools/run-uq-studies.py \
  --easyvvuq-dir /path/to/easyvvuq \
  --homepot-path /path/to/homepot-client
```

Or run a single study directly:

```bash
EASYVVUQ_DIR=/path/to/easyvvuq \
HOMEPOT_PATH=/path/to/homepot-client \
MPLBACKEND=Agg \
  /path/to/easyvvuq/.venv/bin/python \
  uq/study6_failure_predictor/run_failure_predictor_uq.py
```

> **Note:** The homepot `.venv` does not have `chaospy` or `easyvvuq`. Always
> use the EasyVVUQ venv Python for running studies.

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
**manually chosen weights and thresholds**. Nobody has previously checked:

- Whether the chosen weights actually reflect the intended priorities.
- Whether some metrics are redundant (changing them makes no difference to the score).
- Whether the thresholds in `ai/config.yaml` are where the code actually reads them from.
- Whether realistic production device states (not just the specific test cases)
  produce sensible scores.

UQ provides a principled, quantitative way to answer all of these questions.

---

## Setup

### 1. Clone EasyVVUQ (dev branch)

EasyVVUQ is not on PyPI.  Clone the **dev** branch, which ships an install
script and the latest compatible dependencies:

```bash
git clone -b dev https://github.com/UCL-CCS/EasyVVUQ.git /home/demouser/easyvvuq
```

> **Note:** If you already have EasyVVUQ cloned elsewhere, point
> `EASYVVUQ_DIR` at it in the steps below.

### 2. Run the install script

The EasyVVUQ dev branch ships an install script that creates a virtual
environment, installs all dependencies (chaospy, scipy, matplotlib, numpy,
PyYAML, psutil, …), installs EasyVVUQ in editable mode, and runs a smoke
test:

```bash
cd /home/demouser/easyvvuq
bash install_EasyVVUQ.sh
```

This creates `/home/demouser/easyvvuq/.venv` with everything needed.  No separate
`uq/requirements.txt` is required — the EasyVVUQ dev branch's own
requirements cover all UQ study dependencies.

> **Why a separate venv?**  EasyVVUQ and its dependency stack (chaospy,
> scipy, matplotlib) are kept out of the production `.venv` to avoid version
> conflicts with the backend's dependencies (chromadb, psutil, etc.) and to
> keep the production deployment lightweight.

### 2b. Server environment without a C compiler

The install script's Step 5 runs `pip install -r requirements.txt`, which
includes `pycairo==1.29.0` and other packages that need a C compiler (gcc).
On servers without `build-essential` (or without `sudo`), this step fails.

**Workaround:** use the provided setup script, which skips the
compiler-dependent packages, installs pre-built wheels where available, and
applies two small patches to EasyVVUQ (optional backend imports and an
`isinstance` guard):

```bash
scripts/setup-uq-venv.sh
```

The patches are in `patches/`:
- `easyvvuq-optional-backends.patch` — makes QCG/Kubernetes/Slurm imports optional
- `easyvvuq-action-statuses-guard.patch` — guards `isinstance(self.pool, QCGPJPool)`

These patches are only needed until EasyVVUQ handles missing optional backends
gracefully.  They are documented here so the EasyVVUQ maintainers can
incorporate them upstream.

> **Note:** On the production server, EasyVVUQ is installed under
> `/home/demouser/easyvvuq` (because `/opt` is not writable by the deploy
> user).  Override the path on other machines with `EASYVVUQ_DIR`:
> ```bash
> EASYVVUQ_DIR=/path/to/easyvvuq scripts/run-uq-study.sh study1_anomaly
> ```

### 3. Run a study

Each study is self-contained.  From the `homepot-client` root:

```bash
# Study 1
HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python uq/study1_anomaly/run_anomaly_uq.py

# Study 2
HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python uq/study2_simulator/run_simulator_uq.py

# Study 3
HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python uq/study3_push/run_push_uq.py

# Study 4
HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python uq/study4_extended/run_extended_uq.py

# Study 5
HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python uq/study5_gates/run_gates_uq.py

# Study 6
HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python uq/study6_failure_predictor/run_failure_predictor_uq.py

# Study 7
HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python uq/study7_context_budget/run_context_budget_uq.py

# Study 8 — select a simulated LLM provider (ollama default; openai/anthropic for fast rates)
STUDY8_PROVIDER=anthropic HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python uq/study8_llm_sensitivity/run_llm_sensitivity_uq.py

# Study 9 — security posture (about 30-90 min; baseline only, no EasyVVUQ:
#   python uq/study9_security_posture/security_model.py)
HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python uq/study9_security_posture/run_security_uq.py
```

Results are printed to stdout.  Plots are saved to the `figs/` subdirectory of
each study (gitignored, created at runtime).  `MPLBACKEND=Agg` is required on
headless servers.

> **Tip:** Use the helper script `scripts/run-uq-study.sh` to avoid
> typing the environment variables every time:
> ```bash
> scripts/run-uq-study.sh study1_anomaly
> ```

---

## Studies at a glance

| # | Study | Model under analysis | Method | Samples | Status |
|---|---|---|---|---|---|
| 1 | [Anomaly Detector Sensitivity](../docs/uq/study1-anomaly.md) | `ai/anomaly_detection.py` | PCE order 2, Sobol | 2 187 | Done |
| 2 | [Simulator Scenario Boundary Validation](../docs/uq/study2-simulator.md) | `DeviceSimulatorEndpoint._generate_metrics_for_scenario()` | MCSampler / Saltelli, Sobol | 16 200 | Done |
| 3 | [Push Notification Delivery Reliability](../docs/uq/study3-push.md) | Push notification delivery model | MCSampler / Saltelli, Sobol | 35 000 + 21 000 | Done |
| 4 | [Extended Anomaly Detector Sensitivity](../docs/uq/study4-extended.md) | `ai/anomaly_detection.py` (extended) | MCSampler / Saltelli, Sobol | 19 800 | Done |
| 5 | [Validation Gate B Sensitivity](../docs/uq/study5-gates.md) | `ai/gates/gate_b.py` — `DataIntegrityGate.evaluate()` | MCSampler / Saltelli, Sobol | 18 000 | Done |
| 6 | Failure Predictor Sensitivity | `ai/failure_predictor.py` — `FailurePredictor.predict_device_failure()` | PCE order 2, Sobol | 81 | Done |
| 7 | Context Budget Sensitivity | `ai/context_builder.py` + `ai/doc_retriever.py` (Stage 1) | PCE order 2, Sobol | 81 | Done |
| 8 | Real LLM Sensitivity (Phase B) | `ai/agent.py` + `ai/llm.py` (Stage 2) | PCE order 2, Sobol | 243 | Done |
| 9 | [Security Posture Sensitivity](../docs/uq/study9-security-posture.md) | `AnomalyDetector.check_anomaly()` + `ai/anomaly_levels.py`, replayed through agent/scan timing | MCSampler (Latin hypercube) / Saltelli, Sobol | 38 400 | Done |

---

## Key Findings (from server runs)

All 8 studies were executed on the production server (EasyVVUQ, Python 3.12.3).
Sobol indices matched the expected analytical values, confirming the models
are correct.

| Study | Key Finding |
|-------|-------------|
| 1 (Anomaly) | `consecutive_failures` (0.45) and `error_rate` (0.137) dominate; `network_latency_ms` (0.10) and `flapping_count` (0.07) secondary |
| 2 (Simulator) | `consecutive_failures` dominates `degraded` (0.37) and `high_errors` (0.96); `error_rate` in `low_memory` (1.16) |
| 3 (Push) | `wifi_signal_dbm` (0.66) and `network_latency_ms` (0.32) drive `failure_rate`; `success_rate` is minor (0.09) |
| 4 (Extended) | `error_rate` (low_memory, 1.11) and `consecutive_failures` (high_errors, 0.24) drive; the new device-health signals add no variance (degraded is saturated) |
| 5 (Gate B) | `continuity_gap_seconds` dominates `gappy` (0.93); `freshness_max_age_seconds` dominates `degraded` (0.46) |
| 6 (Failure Predictor) | `resource_risk` dominates (Sobol 0.45), matching the 0.35 weight; weights are well-calibrated (indices ∝ squared weights) |
| 7 (Context Budget) | `context_budget` is binding (0.64 of `context_length`); `n_results` (0.88) and `chunk_size` (0.34) drive retrieval |
| 8 (Real LLM) | `num_predict` (0.55) and `generation_rate` (0.18) dominate latency (Anthropic ~6.6s); `temperature` has zero effect |
| 9 (Security posture) | Live scan never scores disk encryption (17.5% of single-failure devices missed); every Linux device without AV is permanently Level 2; detection time set by `security_interval_seconds` and `persistent_breach_count` |

### Cross-study insights

1. **Cloud providers cut latency ~10×.** Study 8 (Anthropic) shows mean latency 6.6s,
   vs ~70s for the Ollama-CPU baseline. `generation_rate` (Sobol 0.18) is the hardware
   lever.

2. **Context budget is binding.** Study 7 shows `context_budget` has Sobol 0.64 for
   the final context length — the default cap is frequently hit. Raising it increases
   the context (and prompt size/latency), so it is not a "free" knob.

3. **Failure predictor weights are well-calibrated.** Study 6 confirms the
   hand-tuned weights (0.35/0.30/0.20/0.15) produce Sobol indices proportional
   to squared weights. No re-tuning needed.

4. **Network conditions dominate push reliability.** Study 3 shows Wi-Fi signal (0.66)
   and latency (0.32) drive `failure_rate` more than the per-device success rate.

5. **Gate B gap tolerance is the primary data-quality lever.** Study 5 shows
   `continuity_gap_seconds` (gappy, 0.93) and `freshness_max_age_seconds`
   (degraded, 0.46) dominate.

---

## What each study does

Each study answers a different question about a different model. They are kept
separate (rather than combined into one analysis) because they use different
sampling strategies, different input sets, and different quantities of interest.

### Study 1 — Anomaly Detector Sensitivity (`study1_anomaly/`)

- **Model under analysis:** `ai/anomaly_detection.py` — `AnomalyDetector.check_anomaly()`,
  the rule-based scorer that turns device metrics into an anomaly score (0.0-1.0).
- **Question:** Do the hand-tuned weights and thresholds reflect the intended
  relative importance of the metrics? Which metrics actually drive the score
  across the realistic range of device states?
- **Inputs (7):** `cpu_percent`, `memory_percent`, `disk_percent`, `error_rate`,
  `network_latency_ms`, `flapping_count`, `consecutive_failures`.
- **Method:** Polynomial Chaos Expansion (order 2) + Sobol indices, 2 187 samples.
- **Outputs:** statistical summary (mean, std, percentiles) and first-order Sobol
  indices for `anomaly_score`.
- **When to use:** Engineering tuning — checking that the weights/thresholds in
  `ai/config.yaml` are sensible and that no metric is redundant.

### Study 2 — Simulator Scenario Boundary Validation (`study2_simulator/`)

- **Model under analysis:** the same `AnomalyDetector.check_anomaly()`, but fed
  by `DeviceSimulatorEndpoint._generate_metrics_for_scenario()` so each scenario
  (healthy, high_cpu, low_memory, high_errors, degraded, offline) gets its own
  input distribution.
- **Question:** Does the detector behave correctly in each operational regime?
  (e.g. a healthy device should score ~0; a degraded device should score high;
  CPU spikes alone should not trigger an alert.)
- **Inputs (7):** same as Study 1, but sampled per-scenario with scenario-
  appropriate ranges (some params pinned near zero for "always-off" scenarios).
- **Method:** MCSampler (Saltelli plan) + QMCAnalysis (Sobol with bootstrap CIs),
  ~16 200 samples total across six scenarios.
- **Outputs:** score distributions, Sobol indices per scenario, misclassification
  rates (false positives on healthy, false negatives on degraded/offline).
- **When to use:** Validation — confirming the detector's behaviour across
  realistic device states, not just specific test cases.

### Study 3 — Push Notification Delivery Reliability (`study3_push/`)

- **Model under analysis:** a deterministic expected-value model of push
  notification delivery (success rate × fleet size).
- **Question:** How reliable are push notifications under uncertainty in the
  per-device success rate and fleet size? Which input drives delivery variance?
- **Inputs (2):** `success_rate` (Beta prior), `num_devices` (DiscreteUniform).
- **Method:** MCSampler (Saltelli) + QMCAnalysis (Sobol), 20 000 + 12 000 samples.
- **Outputs:** expected failures, failure rate, campaign time, Sobol indices,
  P(at least k of N succeed), sensitivity to the success-rate prior.
- **When to use:** Operations — sizing push campaigns and understanding
  delivery risk under uncertain per-device success rates.

### Study 4 — Extended Anomaly Detector Sensitivity (`study4_extended/`)

- **Model under analysis:** `AnomalyDetector.check_anomaly()` (extended), now
  scoring the device-health signals added in PR #1099 (battery, temperature,
  CPU speed, Wi-Fi signal) in addition to the original seven.
- **Question:** How do the new device-health parameters affect the anomaly score?
  Which of them drive variance in each scenario?
- **Inputs (11):** the original 7 plus `battery_percent`, `cpu_temp_c`,
  `cpu_speed_mhz` (with `cpu_speed_max_mhz` as a fixed reference),
  and `wifi_signal_dbm`.
- **Method:** MCSampler (Saltelli) + QMCAnalysis (Sobol with bootstrap CIs),
  ~19 800 samples across six scenarios.
- **Outputs:** score distributions and Sobol indices per scenario.
- **When to use:** Sensitivity analysis of the extended detector; complements
  Study 2 (which stays on the original 7 params as a PCE baseline in Study 1).

### Consolidated view

Studies 1 and 2 together answer "which inputs matter most" (globally via PCE,
per-scenario via Saltelli). Study 4 extends Study 2 to the full 11-input space.
Study 3 is independent (different model, different question).

The runner logic is shared (`uq/common/runner.py`) so that adding or changing a
parameter only requires editing the study's shim (its `FLOAT_KEYS`/`INT_KEYS`
list) and its scenario distributions — not the casting or output-writing code.

---

```
uq/
├── README.md                             ← this file — overview, setup, study index
├── common/                               ← shared runner logic for the anomaly studies
│   └── runner.py                         ← run_anomaly(): casting + output writing
├── study1_anomaly/                       ← Study 1: anomaly detector sensitivity (PCE)
│   ├── run_anomaly_uq.py                 ← campaign script
│   ├── anomaly_runner.py                 ← thin shim delegating to common/runner.py
│   ├── anomaly_runner.template           ← EasyVVUQ GenericEncoder template
│   ├── figs/                             ← output plots (gitignored)
│   └── campaign_anomaly_uq/              ← EasyVVUQ working dir (gitignored)
├── study2_simulator/                     ← Study 2: simulator scenario validation (Saltelli)
│   ├── run_simulator_uq.py               ← campaign script
│   ├── anomaly_runner.py                 ← thin shim delegating to common/runner.py
│   ├── anomaly_runner.template           ← EasyVVUQ GenericEncoder template
│   └── figs/                             ← output plots (gitignored)
├── study3_push/                          ← Study 3: push notification delivery reliability (Saltelli)
│   ├── run_push_uq.py                    ← campaign script
│   ├── push_runner.py                    ← deterministic expected-value runner
│   ├── push_runner.template              ← EasyVVUQ GenericEncoder template
│   └── figs/                             ← output plots (gitignored)
└── study4_extended/                      ← Study 4: extended detector sensitivity (Saltelli)
    ├── run_extended_uq.py                ← campaign script
    ├── anomaly_runner.py                 ← thin shim delegating to common/runner.py
    ├── anomaly_runner.template           ← EasyVVUQ GenericEncoder template
    └── figs/                             ← output plots (gitignored)
├── study5_gates/                         ← Study 5: Gate B data integrity sensitivity (Saltelli)
│   ├── run_gates_uq.py                   ← campaign script
│   ├── gate_b_runner.py                  ← pure-Python Gate B evaluator
│   ├── gate_b_runner.template            ← EasyVVUQ GenericEncoder template
│   └── figs/                             ← output plots (gitignored)
└── study6_failure_predictor/             ← Study 6: failure predictor sensitivity (PCE)
    ├── run_failure_predictor_uq.py       ← campaign script
    ├── failure_predictor_runner.py       ← pure-Python failure predictor scorer
    ├── failure_predictor_runner.template ← EasyVVUQ GenericEncoder template
    └── figs/                             ← output plots (gitignored)
├── study7_context_budget/                ← Study 7: context budget sensitivity (PCE)
│   ├── run_context_budget_uq.py          ← campaign script
│   ├── context_budget_runner.py          ← pure-Python context builder model
│   ├── context_budget_runner.template    ← EasyVVUQ GenericEncoder template
│   └── figs/                             ← output plots (gitignored)
├── study8_llm_sensitivity/               ← Study 8: real LLM sensitivity (PCE, 5 params)
│   ├── run_llm_sensitivity_uq.py         ← campaign script
│   ├── llm_sensitivity_runner.py         ← pure-Python LLM inference model
│   ├── llm_sensitivity_runner.template   ← EasyVVUQ GenericEncoder template
│   └── figs/                             ← output plots (gitignored)
├── study9_security_posture/              ← Study 9: security posture sensitivity (Saltelli, 13 params)
│   ├── run_security_uq.py                ← campaign script (baseline + 5 campaigns + invariant checks)
│   ├── security_model.py                 ← fleets + timing replay around the REAL detector and level rules
│   ├── security_runner.py                ← per-sample EasyVVUQ runner
│   ├── security_runner.template          ← EasyVVUQ GenericEncoder template
│   └── figs/                             ← output plots (gitignored)
```

Detailed methodology, results, and recommendations for all studies live in
`docs/uq/study1-anomaly.md`, `docs/uq/study2-simulator.md`,
`docs/uq/study3-push.md`, `docs/uq/study4-extended.md`,
`docs/uq/study5-gates.md`, `docs/uq/study6-failure-predictor.md`,
`docs/uq/study7-context-budget.md`, `docs/uq/study8-llm-sensitivity.md`, and
`docs/uq/results-recommendations.md` (rendered on the published docs site).

All `figs/` and `campaign_*/` directories are gitignored — they are regenerated on
each run. Plots are the primary runtime output of each study.

### Machine-readable results (`results.json`)

Each study now saves a `results.json` file (in the study directory) containing
Sobol indices and descriptive statistics before generating plots. This allows
reading results programmatically without parsing stdout:

```bash
cat uq/study6_failure_predictor/results.json
```

```json
{
  "qois": {
    "failure_probability": {"mean": 0.5, "std": 0.1514, "10%": 0.2983, "90%": 0.6987}
  },
  "sobol": {
    "failure_probability": {"resource_risk": 0.4455, "error_risk": 0.3273, ...}
  }
}
```

### Campaign directory cleanup

Studies 1, 4, 5, 6, 7, and 8 delete their campaign working directories after
results are saved and plots are generated. This keeps disk usage low (~1.3 MB
per full run instead of ~110 MB). The `results.json` file and `figs/` plots
are preserved.

Studies 2 and 3 also clean up per-scenario campaign directories after each
scenario completes.

To retain campaign databases for debugging or re-analysis, set the environment
variable before running:

```bash
KEEP_CAMPAIGN=1 EASYVVUQ_DIR=/home/demouser/easyvvuq \
  /home/demouser/easyvvuq/.venv/bin/python \
  tools/run-uq-studies.py
```

Campaign databases allow re-running the PCE/QMC analysis without re-executing
the model (useful for experimenting with different analysis methods). They are
not needed for normal study runs.
