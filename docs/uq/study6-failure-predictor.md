# Study 6 — Failure Predictor Sensitivity

**Status:** Implemented and executed.  
**Script:** `uq/study6_failure_predictor/run_failure_predictor_uq.py`  
**Model wrapper:** `uq/study6_failure_predictor/failure_predictor_runner.py`  
**Model under analysis:** `ai/failure_predictor.py` — `FailurePredictor.predict_device_failure()`

> For setup instructions and an overview of all studies, see [UQ Overview](overview.md).

---

## Table of Contents

1. [Study purpose](#study-purpose)
2. [Background and motivation](#background-and-motivation)
3. [Methodology](#methodology)
4. [How the pipeline works end-to-end](#how-the-pipeline-works-end-to-end)
5. [Results](#results)
6. [Key findings](#key-findings)
7. [Recommendations](#recommendations)

---

## Study purpose

Study 6 asks: **which of the four risk factors in the Failure Predictor actually
drives the predicted failure probability?** The `FailurePredictor` combines four
factors with hand-tuned weights (0.35, 0.30, 0.20, 0.15) that have never been
validated. This study quantifies each factor's contribution to the failure
probability using Sobol sensitivity analysis.

---

## Background and motivation

The `FailurePredictor` in `ai/failure_predictor.py` predicts the likelihood of a
device failing within a configurable time window (default: 24 hours). It combines
four factors:

| Factor | Weight | Internal thresholds | Status |
|--------|--------|---------------------|--------|
| Resource trends (CPU/Memory/Disk) | 0.35 | CPU > 80%, Memory > 85% | Implemented |
| Error frequency and severity | 0.30 | Error rate > 10/day (1.0) or > 5/day (0.6) | Implemented |
| State transition instability | 0.20 | Flapping > 5 (1.0) or > 2 (0.5) | Implemented (PR) |
| Historical health score | 0.15 | Health score < 30 (1.0), < 50 (0.6), < 70 (0.3) | Implemented (PR) |

The scoring logic is:

```
risk_score = 0.35 * resource_risk + 0.30 * error_risk + 0.20 * state_risk + 0.15 * health_risk
failure_probability = min(1.0, max(0.0, risk_score))
```

Risk levels: low (≤ 0.2), medium (0.2–0.5), high (0.5–0.8), critical (> 0.8).

The weights and risk bands live in `failure_prediction` in `ai/config.yaml`. Both
`FailurePredictor` and the study runner read them from there, with the same
fallback values.

The weights were written by hand and never validated. The key questions are:

1. **Do the weights reflect the intended relative importance of the factors?**
2. **Which factor actually drives failure predictions?**
3. **Is the predictor over-reliant on one factor?**

---

## Methodology

### Why PCE (not MCSampler)

The Failure Predictor's scoring logic is a **linear combination** of four inputs,
capped at 1.0. With only 4 inputs, PCE order 2 requires just 3⁴ = 81 samples,
which is very manageable. PCE gives analytical Sobol indices (more accurate than
MC estimates) and is the same method used in Study 1 for consistency.

### Sampling plan

- **d = 4** inputs, **PCE order 2** → 3⁴ = **81 samples**
- All inputs are Uniform(0, 1) spanning the full range of each risk factor
- Executed with `ThreadPoolExecutor` (single-process, fast)

### Input distributions

| Parameter | Distribution | Range | Notes |
|-----------|-------------|-------|-------|
| `resource_risk` | Uniform | 0 – 1 | 0 = no resource issues, 1 = critical |
| `error_risk` | Uniform | 0 – 1 | 0 = no errors, 1 = critical error rate |
| `state_risk` | Uniform | 0 – 1 | 0 = stable, 1 = highly unstable |
| `health_risk` | Uniform | 0 – 1 | 0 = healthy, 1 = critical health decline |

All four inputs are independent Uniform(0, 1) distributions. This is the
maximum-entropy choice: no prior assumptions about which factors are more
likely to be elevated.

### How the pipeline works end-to-end

```
EasyVVUQ campaign  (run_failure_predictor_uq.py)
│
├─ PCESampler (order 2) → 81 input combinations
│
├─ GenericEncoder        → writes each set of values into input.json
│                           (template: failure_predictor_runner.template)
│
├─ ExecuteLocal          → for each sample, runs:
│                              failure_predictor_runner.py
│                                  reads input.json
│                                  computes failure_probability and risk_level
│                                  writes output.json
│
├─ JSONDecoder           → collects results into campaign database
│
└─ PCEAnalysis           → fits the polynomial and computes:
                               - mean, std, percentiles of failure_probability
                               - first-order Sobol indices for all 4 inputs
```

### Run

```bash
# From the homepot-client root:
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study6_failure_predictor/run_failure_predictor_uq.py
```

---

## Results

The campaign ran successfully: **81 PCE samples (4 inputs)**. The analytical
prediction was confirmed exactly (re-checked in December 2026, #1260, after the
runner was changed to read its weights from `ai/config.yaml`; results unchanged).

### Statistical summary

| Stat | Value |
|------|-------|
| Mean | 0.500 |
| Std | 0.151 |
| 10th percentile | 0.305 |
| 90th percentile | 0.698 |

![Distribution of failure probability](images/hist_failure_probability.png)

### First-order Sobol indices

Since the model is a **linear combination** of independent Uniform inputs,
the first-order Sobol indices are exactly proportional to the squared weights
(confirmed by the run):

| Parameter | Weight | Sobol (failure_probability) |
|-----------|--------|------------------------------|
| `resource_risk` | 0.35 | **0.445** |
| `error_risk` | 0.30 | **0.327** |
| `state_risk` | 0.20 | **0.145** |
| `health_risk` | 0.15 | **0.082** |

(0.35² / 0.275 = 0.445, etc. — the indices sum to ~1.0, confirming no interaction
effects.)

![First-order Sobol indices](images/sobol_failure_probability.png)

## Key findings

1. **The code matches its formula.** The Sobol indices (0.445 / 0.327 / 0.145 /
   0.082) equal the squared weights divided by their sum. For a weighted sum of
   independent inputs with the same range this is guaranteed by the maths, so it
   confirms the implementation, not that the weights are right. Whether
   0.35/0.30/0.20/0.15 is the right blend can only be judged against real device
   failure outcomes.

2. **No interaction effects.** The first-order indices sum to ~1.0, confirming the
   model is a linear combination of independent inputs (the 1.0 cap rarely triggers).

3. **Typical failure probability is 0.5 (medium risk).** Mean 0.500, std 0.151 —
   the predictor is centered on medium risk across the uniform input space.

---

## Recommendations

1. **Keep the weights for now, and check them against real outcomes.** The Sobol
   indices (0.445/0.327/0.145/0.082) show each factor's share follows from its
   weight, as designed. They do not show the weights predict failures well; that
   needs labelled failure data from real devices. The runner reads the weights and
   risk bands from `failure_prediction` in `ai/config.yaml`, so a future re-tune is
   picked up by this study automatically.

2. **The two previously-simplified factors are now confirmed.** `state_risk` (0.145)
   and `health_risk` (0.082) contribute meaningfully, justifying their implementation.

3. **The model is linear (capped at 1.0).** The cap rarely triggers (all inputs
   would need to be near 1.0). The Sobol indices should sum to ~1.0, confirming
   no interaction effects.

4. **For a more realistic study**, the inputs should be correlated (e.g., high
   resource usage often correlates with high error rates). But for an initial
   sensitivity study, independent Uniform(0,1) is the right starting point.

5. **The risk_level thresholds (0.2, 0.5, 0.8)** create a piecewise-constant
   mapping from failure_probability to risk_level. This could be studied
   separately (how sensitive is the risk_level to the thresholds?). But the
   primary QoI (failure_probability) is continuous and well-suited for PCE.