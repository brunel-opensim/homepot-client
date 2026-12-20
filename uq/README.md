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
- **`results*.json`** — machine-readable Sobol indices and statistics (file names
  per study are listed under
  [Machine-readable results](#machine-readable-results-results-json-files)).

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

The "Reference S1 / ST" columns in the Study 2 and Study 4 docs come from an
in-process check with 20,000 random samples per matrix (no EasyVVUQ needed,
about 20 s per study):

```bash
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/common/reference_sobol.py --study 2
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/common/reference_sobol.py --study 4
```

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
| 2 | [Simulator Scenario Boundary Validation](../docs/uq/study2-simulator.md) | `DeviceSimulatorEndpoint._generate_metrics_for_scenario()` | MCSampler (Latin hypercube) / Saltelli, Sobol | 16 200 | Done |
| 3 | [Push Notification Delivery Reliability](../docs/uq/study3-push.md) | Push notification delivery model | MCSampler (Latin hypercube) / Saltelli, Sobol | 35 000 + 12 000 | Done |
| 4 | [Extended Anomaly Detector Sensitivity](../docs/uq/study4-extended.md) | `ai/anomaly_detection.py` (extended) | MCSampler (Latin hypercube) / Saltelli, Sobol | 23 400 | Done |
| 5 | [Validation Gate B Sensitivity](../docs/uq/study5-gates.md) | Gate B rules from `ai/gates/gate_b.py` (re-implemented in `gate_b_runner.py`) | MCSampler (Latin hypercube) / Saltelli, Sobol | 18 000 | Done |
| 6 | Failure Predictor Sensitivity | `ai/failure_predictor.py` — `FailurePredictor.predict_device_failure()` | PCE order 2, Sobol | 81 | Done |
| 7 | Context Budget Sensitivity | `ai/context_builder.py` + `ai/doc_retriever.py` (Stage 1) | PCE order 2, Sobol | 81 | Done |
| 8 | Real LLM Sensitivity (Phase B) | `ai/agent.py` + `ai/llm.py` (Stage 2) | PCE order 2, Sobol | 243 | Done |
| 9 | [Security Posture Sensitivity](../docs/uq/study9-security-posture.md) | `AnomalyDetector.check_anomaly()` + `ai/anomaly_levels.py`, replayed through agent/scan timing | MCSampler (Latin hypercube) / Saltelli, Sobol | 38 400 | Done |

---

## Key Findings (from server runs)

Studies 1–8 were executed on the production server (EasyVVUQ, Python 3.12.3);
Study 9 and the #1260 re-runs were run locally with the same EasyVVUQ version:
Studies 2, 4 and 5 with Latin hypercube and the centred first-order estimator
(`uq/common/sobol.py`), Studies 3 and 9 with the centred estimator (their rule was
already Latin hypercube), and Study 6 re-checked after its runner was changed to
read the weights from `ai/config.yaml` (results unchanged). Studies that use `MCSampler` use
`rule="latin_hypercube"`; see
[EasyVVUQ Sampling Methods](../docs/uq/easyvvuq-sampling-methods.md) for why
`rule="sobol"` must not be used with `QMCAnalysis`.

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
- **Method:** MCSampler (Latin hypercube, Saltelli plan) + centred QMCAnalysis
  (Sobol with bootstrap CIs), 16 200 samples total across six scenarios.
- **Outputs:** score distributions, Sobol indices per scenario, misclassification
  rates (false positives on healthy, false negatives on degraded/offline).
- **When to use:** Validation — confirming the detector's behaviour across
  realistic device states, not just specific test cases.

### Study 3 — Push Notification Delivery Reliability (`study3_push/`)

- **Model under analysis:** a deterministic expected-value model of push
  notification delivery (success rate × fleet size, degraded by network
  conditions).
- **Question:** How reliable are push notifications under uncertainty in the
  per-device success rate, fleet size and network conditions? Which input drives
  delivery variance?
- **Inputs (5):** `success_rate` (Beta prior), `num_devices` (DiscreteUniform),
  `delivery_delay_ms`, `network_latency_ms`, `wifi_signal_dbm` (Uniform).
- **Method:** MCSampler (Latin hypercube, Saltelli plan) + centred QMCAnalysis
  (Sobol), 35 000 main samples at the default `STUDY3_N_MC=5000`, plus three 4 000-sample
  prior-sensitivity campaigns (2 inputs each).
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
- **Method:** MCSampler (Latin hypercube, Saltelli plan) + centred QMCAnalysis
  (Sobol with bootstrap CIs), 23 400 samples across six scenarios.
- **Outputs:** score distributions and Sobol indices per scenario.
- **When to use:** Sensitivity analysis of the extended detector; complements
  Study 2 (which stays on the original 7 params as a PCE baseline in Study 1).

### Study 5 — Validation Gate B Sensitivity (`study5_gates/`)

- **Model under analysis:** Gate B's pass/fail rules from `ai/gates/gate_b.py`,
  re-implemented as a pure function in `gate_b_runner.py` (no database) and fed
  synthetic fleet data for six data-quality scenarios.
- **Question:** How much do Gate B's four thresholds (freshness, continuity gap,
  sustained gap, null ratio) change the gate result for each kind of bad data?
- **Inputs (4):** the four thresholds, Uniform over the ranges in the study doc.
- **Method:** MCSampler (Latin hypercube, Saltelli plan) + centred QMCAnalysis, 3 000
  samples per scenario, 18 000 in total.
- **Outputs:** pass rate, composite score and Sobol indices per scenario.

### Study 6 — Failure Predictor Sensitivity (`study6_failure_predictor/`)

- **Model under analysis:** the scoring blend in
  `FailurePredictor.predict_device_failure()`, with weights and risk bands read
  from `failure_prediction` in `ai/config.yaml`.
- **Inputs (4):** `resource_risk`, `error_risk`, `state_risk`, `health_risk`
  (Uniform 0–1).
- **Method:** PCE order 2 + Sobol, 81 samples.

### Study 7 — Context Budget Sensitivity (`study7_context_budget/`)

- **Model under analysis:** the context assembly in `ai/context_builder.py` and
  `ai/doc_retriever.py` (Stage 1).
- **Inputs (4):** `context_budget`, `n_results`, `chunk_size`, `max_distance`.
- **Method:** PCE order 2 + Sobol, 81 samples.

### Study 8 — Real LLM Sensitivity (`study8_llm_sensitivity/`)

- **Model under analysis:** a latency/token model of `ai/agent.py` + `ai/llm.py`
  (Stage 2), with provider rates chosen by `STUDY8_PROVIDER`.
- **Inputs (5):** `temperature`, `num_predict`, `context_length`,
  `prompt_eval_rate`, `generation_rate`.
- **Method:** PCE order 2 + Sobol, 243 samples.

### Study 9 — Security Posture Sensitivity (`study9_security_posture/`)

- **Model under analysis:** the real `AnomalyDetector.check_anomaly()` and
  `ai/anomaly_levels.py`, replayed through the agent's security loop and the
  5-minute anomaly scan for synthetic fleets.
- **Inputs (13):** posture weights and thresholds, `sensitivity`,
  `critical_score`, `persistent_breach_count` and the agent security interval.
- **Method:** MCSampler (Latin hypercube, Saltelli plan) + centred QMCAnalysis, with an
  Ishigami check of the sampler first; 6 scenarios, 38 400 samples.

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
├── common/                               ← shared helpers for the studies
│   ├── runner.py                         ← run_anomaly(): casting + output writing
│   ├── results_export.py                 ← save_results_json(): results files
│   ├── reference_sobol.py                ← in-process 20,000-sample reference for Studies 2 and 4
│   └── sobol.py                          ← centred first-order estimator for MCSampler studies
├── study1_anomaly/                       ← Study 1: anomaly detector sensitivity (PCE)
│   ├── run_anomaly_uq.py                 ← campaign script
│   ├── anomaly_runner.py                 ← thin shim delegating to common/runner.py
│   ├── anomaly_runner.template           ← EasyVVUQ GenericEncoder template
│   ├── figs/                             ← output plots (gitignored)
│   └── campaign_anomaly_uq/              ← EasyVVUQ working dir (gitignored)
├── study2_simulator/                     ← Study 2: simulator scenario validation (Saltelli)
│   ├── run_simulator_uq.py               ← campaign script
│   ├── scenarios.py                      ← scenario distributions (shared with reference_sobol.py)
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
    ├── scenarios.py                      ← scenario distributions (shared with reference_sobol.py)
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

### Machine-readable results (results JSON files)

Each study saves its Sobol indices and descriptive statistics as JSON in its own
directory before generating plots. The file names depend on the study:

| Study | Files |
|---|---|
| 1, 6, 7, 8 | `results.json` |
| 2, 4, 5 | `results_<scenario>.json` (one per scenario) |
| 3 | `results_nominal.json` (main campaign) and `results_<prior>.json` (one per `success_rate` prior) |
| 9 | `results_baseline.json`, `results_<scenario>.json` and `results_summary.json` |

This allows reading results programmatically without parsing stdout:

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
per full run instead of ~110 MB). The results JSON files and `figs/` plots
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
