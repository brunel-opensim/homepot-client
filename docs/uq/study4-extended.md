# Study 4 — Extended Anomaly Detector Sensitivity

**Status:** Implemented and executed. Re-run with `rule="latin_hypercube"` and the
centred first-order estimator in December 2026 (#1260).  
**Script:** `uq/study4_extended/run_extended_uq.py`  
**Model wrapper:** `uq/study4_extended/anomaly_runner.py`  
**Model under analysis:** `ai/anomaly_detection.py` — `AnomalyDetector.check_anomaly()` (extended)

> For setup instructions and an overview of all studies, see [UQ Overview](overview.md).

---

## Table of Contents

1. [Study purpose](#study-purpose)
2. [Background and motivation](#background-and-motivation)
3. [Methodology](#methodology)
4. [Input distributions per scenario](#input-distributions-per-scenario)
5. [How the pipeline works end-to-end](#how-the-pipeline-works-end-to-end)
6. [Results](#results)
7. [Key findings](#key-findings)
8. [Recommendations](#recommendations)

---

## Study purpose

Study 4 extends Study 2's scenario boundary validation to the **full 11-input detector**.
Studies 1 and 2 analyse the detector with its original seven metrics (CPU, memory, disk,
error rate, latency, flapping, consecutive failures). PR #1099 added four new device-
health signals to the detector — battery, temperature, CPU speed (throttling), and
Wi-Fi signal strength. Study 4 asks whether those new signals behave correctly across
the same six simulator scenarios.

Specifically, Study 4 looks at three things:

1. **Extended separation:** whether adding the new signals changes the score
   distributions or alert rates for any scenario.
2. **New-signal driver attribution:** which of the four new parameters (battery,
   temperature, CPU speed, Wi-Fi signal) actually drives score variance within each
   scenario, via Sobol indices.
3. **Threshold calibration:** whether the new thresholds (battery ≤ 20%, temp > 85°C,
   throttle ratio < 0.5, Wi-Fi < −80 dBm) produce sensible fire probabilities
   across the scenario ranges.

This study complements Study 2 (which stays on the original seven params as a
regression baseline) and Study 1 (which stays on PCE for global sensitivity of the
original seven). Study 4 uses MCSampler/Saltelli because PCE order 2 at 11 inputs
would require ~177 000 samples.

---

## Background and motivation

The `AnomalyDetector` in `ai/anomaly_detection.py` was extended in PR #1099 with
four new device-health signals:

| Signal | Metric key | Threshold | Score added if triggered |
|---|---|---|---|
| Low battery | `battery_percent` | ≤ 20% (and not charging) | **+0.30** |
| High temperature | `cpu_temp_c` / `system_temp_c` | > 85°C | **+0.30** |
| CPU throttling | `cpu_speed_mhz` / `cpu_speed_max_mhz` | ratio < 0.5 | **+0.20** |
| Weak Wi-Fi signal | `wifi_signal_dbm` | < −80 dBm | **+0.20** |

These thresholds are defined in `ai/config.yaml` under `anomaly_detection.thresholds`
and have sensible defaults in `anomaly_detection.py`.

The four signals are collected by the device agent (PR #1098 for network throughput,
RSSI, and active connections; PR #1099 for battery, temperature, and CPU speed) and
persisted in `DeviceMetrics.extra_metrics`. The background anomaly scan reads them
from `extra_metrics` and passes them to `check_anomaly()`.

> **Note (battery health):** Two additional battery-health signals were added
> later and are **not** part of this study's 11-parameter space:
>
> | Signal | Metric key | Threshold | Score added if triggered |
> |---|---|---|---|
> | Battery degraded | `battery_soh_percent` | ≤ 80% | **+0.30** |
> | High cycle count | `battery_cycle_count` | > 500 | **+0.20** |
>
> `battery_soh_percent` is the cell's state-of-health (`FullChargeCapacity /
> DesignCapacity`); `battery_cycle_count` is the number of full charge/discharge
> cycles. Both are collected OS-specifically (Windows WMI, macOS ioreg, Linux
> sysfs) and stored in `extra_metrics`.

The key questions for Study 4 are:

1. **Do the new signals fire in the right scenarios?** (e.g. degraded devices should
   trigger battery/temp/speed/signal anomalies; healthy devices should not.)
2. **Which new signal dominates score variance in each scenario?** (Sobol indices.)
3. **Are the thresholds well-calibrated?** (Fire probabilities should be in the
   20–80% range for meaningful variance, not near 0% or 100%.)

---

## Methodology

### Why EasyVVUQ MCSampler (not PCE)

Study 4 uses the same Saltelli/MCSampler approach as Study 2. PCE order 2 with 11
inputs would require 3¹¹ ≈ 177 000 samples, which is infeasible. MCSampler with
Saltelli gives 3 900 samples per scenario (N_MC = 300, d = 11, total = 300 × 13).

The `AnomalyDetector` is piecewise-constant (threshold comparisons), so polynomial
surrogates (PCE/SC) would need very high order to approximate discontinuities.
Plain MC (Saltelli plan) is unbiased and free of Gibbs-like artefacts.

The study uses `rule="latin_hypercube"` (with `seed=42`) and
`centred_qmc_analysis()` from `uq/common/sobol.py`. Before #1260 it used
`rule="sobol"`, whose two sample halves are correlated (up to 0.79 here), and
EasyVVUQ's own first-order formula, which is wrong when the score's mean is large
compared with its spread. See [EasyVVUQ Sampling Methods](easyvvuq-sampling-methods.md).

### Sampling plan

- **d = 11** inputs per scenario, **N_MC = 300** (`STUDY4_N_MC`) → 300 × (11 + 2) = **3 900 Saltelli samples per scenario**
- 6 scenarios × 3 900 = **23 400 total `AnomalyDetector` calls**
- Continuous `cp.Uniform` distributions for all inputs; fixed parameters use
  `cp.Uniform(x, x)` (constant) so they participate in the Saltelli plan.
- `cpu_speed_max_mhz` is fixed at 2 400 MHz (a typical POS terminal nominal speed).
- Executed with `ThreadPoolExecutor(max_workers=4)` to bound concurrent subprocess count.

### Input distributions per scenario

For each scenario, the 11 `AnomalyDetector` inputs are assigned `cp.Uniform`
distributions. The original 7 match Study 2 (derived from
`_generate_metrics_for_scenario()`). The 4 new params have scenario-appropriate
ranges designed to exercise both sides of the detector's new thresholds:

| Scenario | battery % | CPU temp °C | CPU speed MHz | Wi-Fi dBm |
|---|---|---|---|---|
| healthy | 80–100 | 40–60 | 2000–2400 | −50 to −30 |
| high_cpu | 60–85 | 70–85 | 1800–2300 | −55 to −40 |
| low_memory | 50–75 | 55–70 | 1900–2300 | −60 to −45 |
| high_errors | 40–70 | 60–75 | 1700–2200 | −70 to −50 |
| degraded | 10–50 | 80–95 | 800–1400 | −90 to −70 |
| offline | 0–ε | 0–ε | 0–ε | −100 to −99 |

*ε = 0.001; near-zero range preserves the Saltelli plan without crossing thresholds.*

The original 7 params (cpu, memory, disk, error_rate, latency, flapping,
consecutive_failures) use the same ranges as Study 2.

### How the pipeline works end-to-end

```
EasyVVUQ campaign  (run_extended_uq.py)
│
├─ MCSampler (Saltelli) → 3 900 input combinations per scenario
│
├─ GenericEncoder        → writes each set of values into input.json
│                           (template: anomaly_runner.template)
│
├─ ExecuteLocal          → for each sample, runs:
│                              anomaly_runner.py
│                                  reads input.json
│                                  calls AnomalyDetector.check_anomaly()
│                                  writes output.json
│
├─ JSONDecoder           → collects results into campaign database
│
└─ QMCAnalysis           → computes from Saltelli samples:
                               - mean, std, percentiles of anomaly_score
                               - first-order Sobol indices for all 11 inputs
                               - bootstrap-based uncertainty estimates internally
```

### Run

```bash
# From the homepot-client root:
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study4_extended/run_extended_uq.py
```

---

## Results

Re-run in December 2026 (#1260) at the default **N_MC = 300: 3,900 samples per
scenario, 23,400 in total**, with `rule="latin_hypercube"` and the centred estimator.
The earlier text reported N_MC = 2,000; the published numbers are now from the
script's default so anyone can reproduce them.

As in Study 2, the scenarios were also evaluated in-process with 20,000 independent
random samples per matrix (260,000 detector calls per scenario) as a reference,
reproduced by `uq/common/reference_sobol.py --study 4` (default `--n 20000 --seed 0`).

### Score distributions by scenario

| Scenario | Mean | Std | P10 | P50 | P90 | Alert (≥0.3) | Critical (≥0.8) |
|---|---|---|---|---|---|---|---|
| healthy | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.0% | 0.0% |
| high_cpu | 0.081 | 0.080 | 0.000 | 0.160 | 0.160 | 0.0% | 0.0% |
| low_memory | 0.491 | 0.151 | 0.160 | 0.560 | 0.560 | 82.8% | 0.0% |
| high_errors | 0.607 | 0.200 | 0.400 | 0.800 | 0.800 | 100.0% | 51.8% |
| degraded | 0.800 | 0.007 | 0.800 | 0.800 | 0.800 | 100.0% | 99.6% |
| offline | 0.800 | 0.000 | 0.800 | 0.800 | 0.800 | 100.0% | 100.0% |

![Anomaly score by simulator scenario (extended, 11 inputs)](images/study4_scenario_violin.png)

### Sobol indices (share of score variance)

| Scenario | Input | S1 [95% CI] | ST | Reference S1 / ST | Earlier `sobol`-rule S1 |
|---|---|---|---|---|---|
| healthy | — (score always 0) | 0 | 0 | 0 / 0 | ≈ 0 |
| high_cpu | `cpu_percent` | **0.95** [0.83, 1.05] | 0.95 | 0.99 / 0.99 | ≈ 0 |
| low_memory | `error_rate` | **1.06** [0.87, 1.25] | 0.98 | 0.99 / 0.99 | 1.11 [0.96, 1.26] |
| high_errors | `consecutive_failures` | **0.99** [0.87, 1.10] | 0.99 | 1.00 / 1.00 | 0.24 [0.14, 0.33] |
| degraded | `consecutive_failures` | 0.66 [−4.67, 1.33] | 0.84 | 0.12 / 0.83 | noise |
| degraded | `cpu_temp_c` | 0.49 [0.32, 1.01] | 0.42 | 0.05 / 0.67 | noise |
| degraded | `flapping_count`, `cpu_percent`, `memory_percent` | ≈ 0 | ≤ 0.08 | ≤ 0.01 / 0.36, 0.20, 0.15 | noise |
| offline | — (score always 0.8) | 0 | 0 | 0 / 0 | ≈ 0 |

![First-order Sobol indices by scenario and metric (extended)](images/study4_sobol_heatmap.png)

### Why `degraded` cannot be resolved at N_MC = 300

The `degraded` score is 0.8 in 99.6% of samples. It drops only when several signals
are below their thresholds at the same time, which happens in about 1 of the 300
base rows. With so few informative rows the campaign's indices are noise (see the
interval for `consecutive_failures`). The 20,000-sample reference resolves it:
first-order indices are all small (≤ 0.12) and the total-order indices are large
(`consecutive_failures` 0.83, `cpu_temp_c` 0.67, `flapping_count` 0.36), so the rare
drop below 0.8 is an interaction, mostly of `consecutive_failures` and `cpu_temp_c`.

---

## Key findings

1. **`degraded` is saturated.** The score is 0.8 in 99.6% of samples, so this
   scenario cannot show which device-health signal matters. The reference run shows
   that the rare cases below 0.8 need both few consecutive failures and a normal CPU
   temperature, so `cpu_temp_c` does take part (ST 0.67) — the earlier statement that
   the new signals add no variance was too strong — but the variance is tiny
   (std 0.007).

2. **The new signals add no false positives.** `healthy` (0.0) and `high_cpu` (0.08)
   stay clean; the extended detector does not flag healthy or CPU-only states.

3. **The stable drivers are the same as in Study 2, and stronger than reported.**
   `high_errors` is decided by `consecutive_failures` (0.99, reference 1.00), not 0.24
   as the earlier run reported. `low_memory` is decided by `error_rate` (1.06,
   reference 0.99) and `high_cpu` by `cpu_percent` (0.95, reference 0.99; the earlier
   run reported ≈ 0).

4. **Scenario separation is preserved.** Mean scores order cleanly (0.0 / 0.08 / 0.49 /
   0.61 / 0.80 / 0.80) and no healthy or CPU-only sample reaches 0.3.

---

## Recommendations

1. **Add a "moderately degraded" scenario** to reveal device-health signal sensitivity.
   The current `degraded` scenario saturates the score (0.8 in 99.6% of samples), so
   the campaign cannot resolve its Sobol indices. A scenario where stability signals alone reach ~0.4–0.6 would leave headroom
   for the device-health signals to drive variance.

2. **Keep the range adjustments** (battery 10–50, signal −90 to −70). Without them the
   device-health checks either never fire or always fire, making their Sobol ≈ 0.

3. **The `high_cpu` temperature range (70–85°C) still does not straddle the 85°C
   threshold** (P=0). If the goal is to test thermal throttling under CPU load, extend
   the range to 75–90°C.

4. **Study 4 complements Study 2** (7 params) — together they confirm the original
   stability drivers remain dominant and that the extended detector introduces no
   false positives. Read total-order (ST) as well as first-order indices: in the
   saturated scenarios the effects are interactions.
