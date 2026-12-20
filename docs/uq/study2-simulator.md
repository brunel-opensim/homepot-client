# Study 2 — Device Simulator Scenario Boundary Validation

**Status:** Implemented and executed. Re-run with `rule="latin_hypercube"` and the
centred first-order estimator in December 2026 (#1260).  
**Script:** `uq/study2_simulator/run_simulator_uq.py`  
**Model wrapper:** `uq/study2_simulator/anomaly_runner.py`  
**Model under analysis:** `backend/src/homepot/app/api/API_v1/Endpoints/DeviceSimulatorEndpoint.py` — `_generate_metrics_for_scenario()`

> For setup instructions and an overview of all studies, see [UQ Overview](overview.md).

---

## Table of Contents

1. [Study purpose](#study-purpose)
2. [Background and motivation](#background-and-motivation)
3. [Methodology](#methodology)
4. [Results](#results)
5. [Key findings](#key-findings)
6. [Recommendations](#recommendations)

---

## Study purpose

Study 2 asks a practical question: **does the simulator generate scenario data that the
anomaly detector interprets in the way operators expect?**

In other words, this study validates the *behavioral boundary* between scenarios such
as `healthy`, `degraded`, and `offline` from the detector's perspective, not just from
their nominal labels.

Specifically, Study 2 looks at three things:

1. **Separation:** whether scenario score distributions are distinct enough to avoid
   overlap at the alert threshold.
2. **Boundary reliability:** whether clearly healthy data stays below alert, and clearly
   degraded/offline data stays above alert (false positive / false negative checks).
3. **Driver attribution:** which input metrics actually control score variation inside
   each scenario (via Sobol indices), so we can see whether scenario names match the
   detector's true decision path.

This is important because the simulator is used to seed test and demo data. If scenario
definitions and detector logic are misaligned, teams can get misleading confidence from
dashboard behaviour or alerting tests. Study 2 therefore serves as a **calibration and
quality-control check** for simulator-generated data under the current detector design.

---

## Background and motivation

The device simulator generates synthetic device metrics in six named scenarios:
`healthy`, `high_cpu`, `low_memory`, `high_errors`, `degraded`, and `offline`. Each
scenario is defined by hand-picked `random.uniform(low, high)` ranges for each metric
in `_generate_metrics_for_scenario()`.

These scenarios are used to populate the database for testing and dashboards. There was
previously no guarantee that:

1. The scenarios produce **statistically distinct** anomaly scores — a "healthy" device
   might score the same as a "degraded" one.
2. "Healthy" samples do not accidentally score above the anomaly threshold (false
   positives in the test data used to validate the alerting system).
3. Scenario labels correspond to expected detector behaviour (for example, whether a
   scenario named for one stressor is not in practice dominated by another metric in
   the detector's threshold logic).

---

## Methodology

### Why EasyVVUQ MCSampler

Study 2 uses EasyVVUQ so that all three studies share a consistent campaign/analysis
framework and so that **Sobol sensitivity indices** are available from the same Saltelli
sample set.

EasyVVUQ's `MCSampler` generates a **Saltelli sampling plan**: two base matrices
$A$ and $B$ of size $N_{MC} \times d$ are drawn, then $d$ crossed matrices
$A_B^{(i)}$ are formed. Total samples = $N_{MC} \times (d + 2)$.

Two details matter for correct indices (see
[EasyVVUQ Sampling Methods](easyvvuq-sampling-methods.md)):

- The study uses `rule="latin_hypercube"` (with `seed=42`). Until #1260 it used
  `rule="sobol"`, whose two halves are correlated (up to 0.79 here), which breaks the
  Saltelli estimator.
- Indices are computed with `centred_qmc_analysis()` from `uq/common/sobol.py`.
  EasyVVUQ's own first-order formula is not shift-invariant and gives wrong values
  when the score's mean is large compared with its spread (for example `offline`,
  where the score is 0.8 almost always).

**Why Monte Carlo, not Stochastic Collocation:** the `AnomalyDetector` is
**piecewise-constant** — it contains only threshold comparisons, producing step
discontinuities in the input-output map. Polynomial surrogates (SC or PCE) require
very high order to approximate discontinuities accurately. Plain MC (Saltelli plan)
is unbiased and free of Gibbs-like artefacts.

### Sampling plan

- **d = 7** inputs per scenario, **N_MC = 300** (`STUDY2_N_MC`) → 300 × (7 + 2) = **2,700 Saltelli samples per scenario**
- 6 scenarios × 2,700 = **16 200 total `AnomalyDetector` calls**
- Continuous `cp.Uniform` distributions for all inputs; fixed-zero parameters use
  `cp.Uniform(0, ε)` with ε = 0.001 so they participate in the Saltelli plan without
  crossing any threshold.
- Executed with `ThreadPoolExecutor(max_workers=4)` to bound concurrent subprocess count.

### Input distributions per scenario

For each scenario, the 7 `AnomalyDetector` inputs are assigned `cp.Uniform`
distributions whose bounds are derived from `_generate_metrics_for_scenario()`.
`flapping_count` and `consecutive_failures` are assigned scenario-appropriate ranges
matching the values generated by the simulator:

| Scenario | cpu % | mem % | disk % | error_rate | latency ms | flapping | consec. failures |
|---|---|---|---|---|---|---|---|
| healthy | 50–70 | 60–75 | 50–65 | 0–2% | 20–50 | 0–1 | 0–ε |
| high_cpu | 85–95 | 70–80 | 55–70 | 1.2–4.7% | 50–100 | 1–3 | 0–1 |
| low_memory | 65–80 | 90–95 | 60–75 | 3.3–12.5% | 40–80 | 1–3 | 0–2 |
| high_errors | 60–75 | 70–85 | 65–80 | 12.5–60% | 80–150 | 2–5 | 1–4 |
| degraded | 85–95 | 85–92 | 75–90 | 12.5–65% | 100–200 | 3–7 | 2–6 |
| offline | 0–ε | 0–ε | 0–ε | 0–ε | 0–ε | 5–10 | 6–15 |

*ε = 0.001; near-zero range preserves the Saltelli plan without crossing thresholds.*

### How the pipeline works end-to-end

```
EasyVVUQ campaign  (run_simulator_uq.py)
│
├─ MCSampler (Saltelli) → 2 700 input combinations per scenario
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
                               - first-order Sobol indices for all 7 inputs
                               - bootstrap-based uncertainty estimates internally
```

### Run

```bash
# From the homepot-client root:
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study2_simulator/run_simulator_uq.py
```

---

## Results

Re-run in December 2026 (#1260) at the default **N_MC = 300: 2,700 samples per
scenario, 16,200 in total**, with `rule="latin_hypercube"` and the centred estimator.

To check the campaign numbers, the same scenarios were also evaluated in-process with
20,000 independent random samples per matrix (180,000 detector calls per scenario).
That reference is listed beside each index. It is reproduced by
`uq/common/reference_sobol.py --study 2` (default `--n 20000 --seed 0`), which uses
the same scenario ranges (`scenarios.py`) and the same estimators as the campaign.

### Score distributions by scenario

| Scenario | Mean | Std | P10 | P50 | P90 | Alert (≥0.3) | Critical (≥0.8) |
|---|---|---|---|---|---|---|---|
| healthy | **0.000** | 0.000 | 0.000 | 0.000 | 0.000 | 0.0% | 0.0% |
| high_cpu | 0.080 | 0.080 | 0.000 | 0.160 | 0.160 | 0.0% | 0.0% |
| low_memory | 0.485 | 0.156 | 0.160 | 0.560 | 0.560 | 81.2% | 0.0% |
| high_errors | 0.597 | 0.200 | 0.400 | 0.400 | 0.800 | 100.0% | 49.3% |
| degraded | 0.777 | 0.082 | 0.800 | 0.800 | 0.800 | 100.0% | 91.6% |
| offline | **0.785** | 0.047 | 0.800 | 0.800 | 0.800 | 100.0% | 90.4% |

The distributions are almost the same as the earlier `rule="sobol"` run; only the
Sobol indices changed.

![Anomaly score by simulator scenario — violin plot](images/scenario_violin.png)

![Score severity bands by simulator scenario](images/scenario_severity_bands.png)

### Sobol indices (share of score variance)

S1 is the first-order index with its 95% bootstrap interval, ST the total-order
index. Inputs not listed have S1 and ST below 0.01.

| Scenario | Input | S1 [95% CI] | ST | Reference S1 / ST | Earlier `sobol`-rule S1 |
|---|---|---|---|---|---|
| healthy | — (score always 0) | 0 | 0 | 0 / 0 | 0 |
| high_cpu | `cpu_percent` | **0.89** [0.78, 1.00] | 0.89 | 1.00 / 1.00 | 0.00 |
| low_memory | `error_rate` | **0.90** [0.72, 1.07] | 0.92 | 1.00 / 0.99 | 1.16 |
| high_errors | `consecutive_failures` | **0.96** [0.85, 1.07] | 0.96 | 1.00 / 1.00 | 0.96 |
| degraded | `consecutive_failures` | **0.34** [0.12, 0.51] | **0.97** | 0.52 / 0.95 | 0.37 |
| degraded | `flapping_count` | 0.08 [0.00, 0.13] | **0.46** | 0.04 / 0.40 | 0.19 |
| degraded | `cpu_percent`, `memory_percent` | ≤ 0.03 | ≤ 0.09 | ≤ 0.01 / ≤ 0.07 | 0.00, 0.08 |
| offline | `flapping_count` | **1.17** [0.93, 1.41] | 1.11 | 1.00 / 1.00 | 1.14 |

![First-order Sobol indices — score sensitivity by scenario and metric](images/sobol_heatmap.png)

### Why some estimates are above 1

True first-order indices lie in $[0, 1]$; the values here are Monte Carlo estimates,
so they can overshoot. `offline` overshoots most because its score is a rare event:
it is 0.8 except when `flapping_count` rounds to exactly 5 (about 10% of samples), so
only about 30 of the 300 base rows carry information. The reference value (1.00)
and the total-order index (1.11) agree that `flapping_count` controls all of it.
Raising `STUDY2_N_MC` narrows the intervals.

### Misclassification rates

| Rate | Value | Interpretation |
|---|---|---|
| False positive (`healthy` scores ≥ 0.3) | **0.0%** | No healthy simulator device triggers an alert |
| False negative (`degraded` scores < 0.3) | **0.0%** | All degraded samples are correctly flagged |
| False negative (`offline` scores < 0.3) | **0.0%** | All offline samples are correctly flagged |
| False negative (`high_errors` scores < 0.3) | **0.0%** | All high-error samples are correctly flagged |

---

## Key findings

1. **Scenarios are well-separated at the 0.3 alert threshold.** `healthy` never
   triggers an alert; `degraded`, `offline` and `high_errors` always do.

2. **`high_cpu` never alerts, and CPU is the only thing that moves its score.** The
   earlier run reported CPU S1 ≈ 0, which was an artefact of the `sobol` rule. In
   fact CPU explains all of the variance (S1 0.89, reference 1.00): the CPU check
   fires in about half of the samples (CPU > 90%), but it adds only 0.16 to the
   score, so it can never reach 0.3 on its own. The blind spot is the CPU weight,
   not the scenario range.

3. **`low_memory` is driven by `error_rate`, not memory.** Memory is above its
   threshold in every sample, so it adds a constant; `error_rate` (S1 0.90,
   reference 1.00) decides whether the score is 0.16 or 0.56.

4. **`degraded` is decided by the two stability signals together.** S1 for
   `consecutive_failures` (0.34) and `flapping_count` (0.08) add up to well under 1,
   while their total-order indices are 0.97 and 0.46. The score is capped at 0.8 and
   only drops below it when both signals are low at once, so their effect is mostly
   an interaction. The earlier run reported them as separate effects (0.37 and 0.19).

5. **False positive and false negative rates are 0%** for the boundary scenarios.

---

## Recommendations

1. **Keep the current 0.3 alert threshold for simulator validation workflows.**
   The boundary scenarios are cleanly separated at this cutoff (`healthy` never alerts;
   `degraded`/`offline` always alert), so it remains a stable baseline for regression checks.

2. **Address the `high_cpu` blind spot in the detector logic.**
   The CPU check fires in about half of the `high_cpu` samples, but its weight (0.2,
   0.16 after sensitivity) cannot reach the 0.3 alert threshold alone, so the scenario
   yields 0% alerts. Prioritize one of:
   - increasing CPU contribution,
   - lowering CPU threshold,
   - adding a duration/sustained-high-CPU condition.

3. **Align scenario naming with dominant score drivers.**
   In `low_memory`, variance is driven primarily by `error_rate` rather than memory. Either
   rebalance input ranges to make memory the principal driver, or rename/document the
   scenario so operators are not misled.

4. **Use Study 2 as a regression gate after detector/simulator changes.**
   Re-run this study whenever thresholds, weights, or scenario ranges change; monitor:
   - false positive / false negative rates,
   - scenario separation at 0.3 and 0.8,
   - Sobol-dominant parameters per scenario, reading total-order (ST) as well as
     first-order (S1) indices, since `degraded` is driven by an interaction.

5. **Document expected behaviour explicitly for stakeholders.**
   Add a short ops note that CPU spikes alone may remain non-alerting unless accompanied
   by other instability signals, until detector tuning is updated.
