# Study 5 — Validation Gate B (Data Integrity) Sensitivity

**Status:** Implemented and executed. Re-run with `rule="latin_hypercube"` and the
centred first-order estimator in December 2026 (#1260).  
**Script:** `uq/study5_gates/run_gates_uq.py`  
**Model wrapper:** `uq/study5_gates/gate_b_runner.py`  
**Model under analysis:** `ai/gates/gate_b.py` — `DataIntegrityGate.evaluate()`

> For setup instructions and an overview of all studies, see [UQ Overview](overview.md).

---

## Table of Contents

1. [Study purpose](#study-purpose)
2. [Background and motivation](#background-and-motivation)
3. [Methodology](#methodology)
4. [Input distributions per scenario](#input-distributions)
5. [How the pipeline works end-to-end](#how-the-pipeline-works-end-to-end)
6. [Results](#results)
7. [Key findings](#key-findings)
8. [Recommendations](#recommendations)
9. [Limitations](#limitations)

---

## Study purpose

Study 5 asks: **how sensitive is the AI trust envelope to Gate B's data-quality
thresholds?** Gate B (Data Integrity) is the second gate in the validation chain.
It evaluates whether accumulated telemetry is complete, fresh, continuous, and
plausible enough to support dependable AI reasoning. Failing Gate B means the
data's substance cannot be trusted, so the envelope falls back to Mode 2
(best-effort analytics, trust ceiling 0.5).

The gate has four tunable thresholds (moved to `config.yaml` in PR #1109):
- `freshness_max_age_seconds` (300s default)
- `continuity_gap_seconds` (1800s default, relaxed from 60s paper value)
- `sustained_gap_seconds` (3600s default)
- `completeness_max_null_ratio` (0.01 default, relaxed from 0)

These thresholds were deliberately relaxed for testing. Study 5 quantifies how
relaxing them affects what data reaches the AI, and which threshold is the most
critical.

---

## Background and motivation

The validation envelope (Fig. 2 in the ICCS2026 paper) runs five gates in
sequence: A (Contract) → B (Data Integrity) → C (Context Readiness) → D
(Permission) → E (Lifecycle). Gate B is the first gate that evaluates actual
telemetry quality. It checks:

1. **Connectivity:** Are there online devices?
2. **Completeness:** What's the null ratio across cpu/memory/disk/latency?
3. **Freshness:** How old is the last telemetry row?
4. **Continuity:** What's the max gap between consecutive health checks?
5. **Gap checks:** Are there sustained gaps (> sustained_gap_seconds)?
6. **Validity:** Are there any values outside [0, 100]?

Gate B's thresholds were relaxed during development for simulated devices:
- `continuity_gap_seconds`: 1800s (paper: 60s) — real devices have irregular heartbeats
- `completeness_max_null_ratio`: 0.01 (paper: 0) — real devices have occasional nulls

These relaxations are documented in `ai/gates/gate_b.py` and `ai/config.yaml`.
Study 5 quantifies the risk of these relaxations using UQ.

The key questions are:

1. **Which threshold is the most critical?** (highest Sobol index)
2. **How sensitive is the trust score to each threshold?**
3. **Are the relaxed testing values safe for production?**
4. **Does Gate B correctly distinguish healthy from degraded data?**

---

## Methodology

### Why EasyVVUQ MCSampler

Gate B is deterministic (rule-based threshold comparisons). The model is
piecewise-constant, so polynomial surrogates (PCE/SC) would need very high
order to approximate discontinuities. Plain MC (Saltelli plan) is unbiased
and free of Gibbs-like artefacts.

The study uses `rule="latin_hypercube"` (with `seed=42`) and
`centred_qmc_analysis()` from `uq/common/sobol.py`. Before #1260 it used
`rule="sobol"`, whose two sample halves are correlated, and EasyVVUQ's own
first-order formula, which is wrong when the output's mean is large compared with
its spread (the `gappy` composite score is 0.99 ± 0.035). See
[EasyVVUQ Sampling Methods](easyvvuq-sampling-methods.md).

### Sampling plan

- **d = 4** inputs per scenario, **N_MC = 500** (`STUDY5_N_MC`) → 500 × (4 + 2) = **3 000 Saltelli samples per scenario**
- 6 scenarios × 3 000 = **18 000 total Gate B evaluations**
- Continuous `cp.Uniform` distributions for all 4 thresholds.
- Executed with `ThreadPoolExecutor(max_workers=4)` to bound concurrent subprocess count.

### Input distributions

The same 4 thresholds are varied across all 6 scenarios (the thresholds don't
change per scenario — only the synthetic fleet data does):

| Parameter | Range | Default | Paper value |
|---|---|---|---|
| `freshness_max_age_seconds` | Uniform(60, 600) | 300 | 300 |
| `continuity_gap_seconds` | Uniform(60, 3600) | 1800 | 60 |
| `sustained_gap_seconds` | Uniform(300, 7200) | 3600 | 3600 |
| `completeness_max_null_ratio` | Uniform(0.0, 0.1) | 0.01 | 0.0 |

### Synthetic fleet data per scenario

Each scenario describes a fleet of 10 devices with known telemetry quality.
The values are the inputs that Gate B's DB queries would return:

| Scenario | Null ratio | Max gap (s) | Freshness age (s) | Range violations | Online devices |
|---|---|---|---|---|---|
| healthy | 0.0 | 30 | 60 | 0 | 10 |
| stale | 0.0 | 30 | 600 | 0 | 10 |
| gappy | 0.0 | 300 | 60 | 0 | 10 |
| incomplete | 0.15 | 30 | 60 | 0 | 10 |
| invalid | 0.0 | 30 | 60 | 5 | 10 |
| degraded | 0.1 | 200 | 400 | 2 | 8 |

### How the pipeline works end-to-end

```
EasyVVUQ campaign  (run_gates_uq.py)
│
├─ MCSampler (Saltelli) → 3 000 input combinations per scenario
│
├─ GenericEncoder        → writes each set of values into input.json
│                           (template: gate_b_runner.template)
│
├─ ExecuteLocal          → for each sample, runs:
│                              gate_b_runner.py
│                                  reads input.json
│                                  generates synthetic fleet data
│                                  evaluates Gate B's core logic
│                                  writes output.json
│
├─ JSONDecoder           → collects results into campaign database
│
└─ QMCAnalysis           → computes from Saltelli samples:
                               - mean, std, percentiles of composite_score
                               - first-order Sobol indices for all 4 thresholds
                               - bootstrap-based uncertainty estimates internally
```

### Run

```bash
# From the homepot-client root:
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study5_gates/run_gates_uq.py
```

---

## Results

Re-run in December 2026 (#1260) at the default **N_MC = 500: 3,000 samples per
scenario, 18,000 in total**, with `rule="latin_hypercube"` and the centred estimator.

### Pass rates by scenario

| Scenario | Pass rate | Mean composite | Std |
|---|---|---|---|
| healthy | 100.0% | 1.000 | 0.000 |
| stale | 0.0% | 0.857 | 0.000 |
| gappy | 93.6% | 0.991 | 0.035 |
| incomplete | 0.0% | 0.857 | 0.000 |
| invalid | 0.0% | 0.857 | 0.000 |
| degraded | 0.0% | 0.619 | 0.073 |

![Gate B pass rate by scenario](images/gate_pass_rate.png)

### Sobol indices for the composite score

For `gappy` and `degraded` the exact indices can be worked out by hand, because each
threshold only decides whether one check passes and the checks are independent. In
`degraded`, freshness passes with probability (600 − 400) / 540 = 0.370 and
continuity with (3600 − 200) / 3540 = 0.960, so the exact first-order indices are
0.370 × 0.630 / V = 0.86 and 0.960 × 0.040 / V = 0.14, with V the sum of the two
Bernoulli variances. In `gappy` only continuity can change, so its index is 1.

| Scenario | Threshold | S1 [95% CI] | ST | Exact | Earlier `sobol`-rule S1 |
|---|---|---|---|---|---|
| healthy | — (always passes) | 0 | 0 | 0 | 0 |
| stale | — (freshness always fails) | 0 | 0 | 0 | 0 |
| gappy | `continuity_gap_seconds` | **1.24** [1.02, 1.46] | 1.07 | 1 | 0.93 |
| incomplete | — (completeness always fails) | 0 | 0 | 0 | 0 |
| invalid | — (validity always fails) | 0 | 0 | 0 | 0 |
| degraded | `freshness_max_age_seconds` | **0.86** [0.76, 0.95] | 0.89 | 0.86 | 0.46 [−0.07, 1.01] |
| degraded | `continuity_gap_seconds` | **0.19** [0.12, 0.26] | 0.15 | 0.14 | 0.13 [−0.15, 0.37] |

`gappy` overshoots 1 because a failure is rare (6.4% of samples, about 32 of the 500
base rows); the exact value and the total-order index agree that continuity decides
all of it. The `sustained_gap_seconds` and `completeness_max_null_ratio` thresholds
have zero effect in every scenario at the sampled ranges.

![First-order Sobol indices by threshold and scenario](images/sobol_gate_thresholds.png)

### Boundary cases: `stale` and `incomplete`

Two scenarios show zero Sobol not because the gate is insensitive, but because their
data values sit at the edge of the sampled threshold ranges:

- **stale** has `freshness_age_seconds=600`, exactly the upper bound of the freshness
  range `[60, 600]`, so the freshness check always fails.
- **incomplete** has `null_ratio=0.15`, above the completeness range `[0, 0.1]`, so the
  completeness check always fails.

Extending those ranges (e.g. freshness to `[60, 1200]`, null ratio to `[0, 0.2]`) would
make the stale and incomplete scenarios informative.

---

## Key findings

1. **`continuity_gap_seconds` is the only threshold that matters for gappy data**
   (exact index 1; estimate 1.24 with a wide interval because failures are rare).

2. **`freshness_max_age_seconds` decides most of the outcome for degraded data**
   (S1 0.86, exact 0.86), with `continuity_gap_seconds` secondary (0.19, exact 0.14).
   The earlier run put freshness at 0.46 with an interval that included 0; the
   ranking was right but the share was about half the true value.

3. **Gate B cleanly separates healthy from degraded data.** healthy always passes;
   stale/incomplete/invalid/degraded always fail (under the sampled ranges). The gate
   is discriminating.

4. **The stale and incomplete scenarios are boundary cases** (data at the range edge),
   so their Sobol is zero — not because the gate is insensitive, but because the sampled
   threshold ranges don't straddle the data. Extend the ranges to make them informative.

---

## Recommendations

1. **Extend the threshold ranges for the boundary scenarios.** `stale` (freshness=600
   vs range `[60, 600]`) and `incomplete` (null ratio 0.15 vs range `[0, 0.1]`) sit at
   the range edge, so their Sobol is zero. Extending to `[60, 1200]` and `[0, 0.2]`
   would make them informative about freshness and completeness sensitivity.

2. **The relaxed thresholds (1800s continuity, 0.01 null ratio) should be validated
   against real device data.** Study 5 quantifies how much they affect the gate
   outcome. If the gate passes with both relaxed and strict values, the relaxation
   is safe. If it only passes with relaxed values, the relaxation is masking real
   data quality issues.

3. **The completeness check only covers 4 columns (cpu, memory, disk, latency).**
   New metrics (battery, temp, wifi signal) are stored in `extra_metrics` (JSON)
   and are not checked. Consider extending the completeness and validity checks
   to include these.

4. **The `window_seconds` (24h) evaluation window** controls how much telemetry
   history is considered. A shorter window (e.g., 1h) would be more responsive
   to recent changes but might miss intermittent issues.

5. **Gate B's `telemetry_checks` and `connectivity_required` flags** are now in
   config.yaml (PR #1109). Setting `telemetry_checks: false` makes Gate B a
   connectivity-only check, which is useful for fleet-summary answers that don't
   depend on telemetry validity.

6. **The trust ceiling (0.5 for Mode 2) bounds the trust score** when Gate B
   fails. Varying this ceiling in UQ would show how much the trust score changes
   with different ceiling values. This is a separate UQ dimension not covered by
   this study.

---

## Limitations

- `gate_b_runner.py` re-implements Gate B's pass/fail rules as a pure function; it
  does not call `DataIntegrityGate.evaluate()`. The rules were re-checked against
  `ai/gates/gate_b.py` in #1260 and match: every check must pass, and the composite
  score is the share of checks that pass. One difference: the runner always counts
  the informational per-device digest check, while the live gate only adds it when
  `telemetry_checks` is on. With the default (`telemetry_checks: true`) the results
  are identical.
- The runner's `trust_score` is Gate B's own composite, capped at the Mode 2 ceiling
  of 0.5 on failure. The live envelope (`ai/gates/envelope.py`) scores the whole
  A–E chain with per-gate weights, so the live trust score is different. Read this
  study as "how the thresholds change Gate B's verdict", not as the live trust score.
- Fleet data is synthetic: each scenario is one fixed set of fleet statistics. The
  pass rates show where each threshold range puts the boundary, not how often real
  fleets fail.