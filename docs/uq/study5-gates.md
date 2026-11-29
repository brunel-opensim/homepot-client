# Study 5 — Validation Gate B (Data Integrity) Sensitivity

**Status:** Implemented (not yet executed).  
**Script:** `uq/study5_gates/run_gates_uq.py`  
**Model wrapper:** `uq/study5_gates/gate_b_runner.py`  
**Model under analysis:** `ai/gates/gate_b.py` — `DataIntegrityGate.evaluate()`

> For setup instructions and an overview of all studies, see [UQ Overview](overview.md).

---

## Table of Contents

1. [Study purpose](#study-purpose)
2. [Background and motivation](#background-and-motivation)
3. [Methodology](#methodology)
4. [Input distributions per scenario](#input-distributions-per-scenario)
5. [How the pipeline works end-to-end](#how-the-pipeline-works-end-to-end)
6. [Expected results](#expected-results)
7. [Key questions this study answers](#key-questions-this-study-answers)
8. [Recommendations](#recommendations)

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

### Sampling plan

- **d = 4** inputs per scenario, **N_MC = 500** → 4 × 500 = **3 000 Saltelli samples per scenario**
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

## Expected results

The study has not yet been executed (EasyVVUQ is not installed in this environment).
Based on Gate B's logic, the expected behaviour is:

### Pass rates by scenario

| Scenario | Expected pass rate | Rationale |
|---|---|---|
| healthy | 100% | All checks pass with any reasonable threshold |
| stale | Low (freshness fails unless threshold ≥ 600) | Freshness age 600s exceeds 300s default |
| gappy | Low (continuity fails unless threshold ≥ 300) | Max gap 300s exceeds 60s default |
| incomplete | Low (completeness fails unless null ratio ≥ 0.15) | 15% nulls exceeds 1% default |
| invalid | 0% | Validity check always fails (range violations > 0) |
| degraded | Mixed | Some checks pass, some fail depending on thresholds |

### Sobol indices (expected)

- **healthy**: All Sobol ≈ 0 (gate always passes, no variance).
- **stale**: `freshness_max_age_seconds` should dominate (it's the only failing check).
- **gappy**: `continuity_gap_seconds` should dominate.
- **incomplete**: `completeness_max_null_ratio` should dominate.
- **invalid**: All Sobol ≈ 0 (validity check always fails, no threshold variation).
- **degraded**: Multiple thresholds may contribute (mixed data quality).

### Key questions this study answers

1. **Which threshold is the most critical?** In the degraded scenario, multiple checks
   fail. The Sobol indices reveal which threshold drives the gate outcome most.
2. **How sensitive is the trust score to each threshold?** The trust score is capped by
   Mode 2's ceiling (0.5) when the gate fails. Varying thresholds changes the pass/fail
   boundary and thus the trust score.
3. **Are the relaxed testing values safe?** If relaxing `continuity_gap_seconds` from
   60s to 1800s changes the gate outcome significantly, the relaxation is risky.
4. **Does Gate B correctly distinguish healthy from degraded data?** The healthy
   scenario should always pass; the degraded scenario should sometimes fail. If both
   always pass or always fail, the gate is not discriminating.

---

## Key findings (to be populated after execution)

*This section will be filled in once the study is run with EasyVVUQ installed.*

---

## Recommendations (preliminary)

1. **The relaxed thresholds (1800s continuity, 0.01 null ratio) should be validated
   against real device data.** Study 5 quantifies how much they affect the gate
   outcome. If the gate passes with both relaxed and strict values, the relaxation
   is safe. If it only passes with relaxed values, the relaxation is masking real
   data quality issues.

2. **The completeness check only covers 4 columns (cpu, memory, disk, latency).**
   New metrics (battery, temp, wifi signal) are stored in `extra_metrics` (JSON)
   and are not checked. Consider extending the completeness and validity checks
   to include these.

3. **The `window_seconds` (24h) evaluation window** controls how much telemetry
   history is considered. A shorter window (e.g., 1h) would be more responsive
   to recent changes but might miss intermittent issues.

4. **Gate B's `telemetry_checks` and `connectivity_required` flags** are now in
   config.yaml (PR #1109). Setting `telemetry_checks: false` makes Gate B a
   connectivity-only check, which is useful for fleet-summary answers that don't
   depend on telemetry validity.

5. **The trust ceiling (0.5 for Mode 2) bounds the trust score** when Gate B
   fails. Varying this ceiling in UQ would show how much the trust score changes
   with different ceiling values. This is a separate UQ dimension not covered by
   this study.