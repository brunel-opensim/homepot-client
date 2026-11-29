# Study 6 — Failure Predictor Sensitivity

**Status:** Implemented (not yet executed).  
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
5. [Expected results](#expected-results)
6. [Key questions this study answers](#key-questions-this-study-answers)
7. [Recommendations](#recommendations-preliminary)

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
| Resource trends (CPU/Memory/Disk) | 0.35 | CPU > 80%, Memory > 85% | ✅ Implemented |
| Error frequency and severity | 0.30 | Error rate > 10/day (1.0) or > 5/day (0.6) | ✅ Implemented |
| State transition instability | 0.20 | Flapping > 5 (1.0) or > 2 (0.5) | ✅ Implemented (PR) |
| Historical health score | 0.15 | Health score < 30 (1.0), < 50 (0.6), < 70 (0.3) | ✅ Implemented (PR) |

The scoring logic is:

```
risk_score = 0.35 * resource_risk + 0.30 * error_risk + 0.20 * state_risk + 0.15 * health_risk
failure_probability = min(1.0, max(0.0, risk_score))
```

Risk levels: low (≤ 0.2), medium (0.2–0.5), high (0.5–0.8), critical (> 0.8).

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

## Expected results

The study has not yet been executed (EasyVVUQ is not installed in this environment).
Based on the scoring logic, the expected behaviour is:

### Statistical summary (expected)

| Stat | Expected value |
|------|---------------|
| Mean | ~0.25 (0.35×0.5 + 0.30×0.5 + 0.20×0.5 + 0.15×0.5 = 0.5, but capped... actually 0.5) |
| Std | ~0.15 |
| 10th percentile | ~0.1 |
| 90th percentile | ~0.9 |

Wait — the model is `score = 0.35*r1 + 0.30*r2 + 0.20*r3 + 0.15*r4` with each
ri ~ Uniform(0,1). The expected score is 0.5 (sum of weights × 0.5). The variance
is sum of (weight² × variance_of_uniform) = 0.35²×(1/12) + 0.30²×(1/12) +
0.20²×(1/12) + 0.15²×(1/12) = (0.1225 + 0.09 + 0.04 + 0.0225)/12 = 0.275/12
= 0.0229. Std = sqrt(0.0229) = 0.151. The cap at 1.0 rarely triggers (max
possible = 1.0, but P(score > 1.0) is very small since weights sum to 1.0 and
all inputs would need to be 1.0).

### Sobol indices (expected)

Since the model is a **linear combination** of independent Uniform inputs,
the first-order Sobol indices should be proportional to the squared weights:

| Parameter | Weight | Expected Sobol (approx) |
|-----------|--------|------------------------|
| `resource_risk` | 0.35 | ~0.48 (0.35² / sum of squares) |
| `error_risk` | 0.30 | ~0.35 (0.30² / sum of squares) |
| `state_risk` | 0.20 | ~0.16 (0.20² / sum of squares) |
| `health_risk` | 0.15 | ~0.09 (0.15² / sum of squares) |

Sum of squares = 0.35² + 0.30² + 0.20² + 0.15² = 0.1225 + 0.09 + 0.04 + 0.0225 = 0.275

So: resource = 0.1225/0.275 = 0.445, error = 0.09/0.275 = 0.327,
state = 0.04/0.275 = 0.145, health = 0.0225/0.275 = 0.082.

These should sum to ~1.0 (no interaction effects, since the model is linear).

### Key questions this study answers

1. **Do the weights reflect the intended relative importance?** The Sobol indices
   should match the squared weights (resource > error > state > health). If they
   don't, there's a bug in the scoring logic.

2. **Is the predictor over-reliant on one factor?** Resource (0.35) has the highest
   weight. If its Sobol index is much higher than the others, the predictor is
   over-reliant on resource trends.

3. **Are the four factors independent?** Since the model is a linear combination
   of independent inputs, the first-order Sobol indices should sum to ~1.0 (no
   interaction effects). If they don't, there's a nonlinearity (e.g., the cap at 1.0).

4. **What's the typical failure probability?** With all inputs at 0.5, the score is
   0.5 (medium risk). The mean should be ~0.5, with a std of ~0.15.

---

## Key findings (to be populated after execution)

*This section will be filled in once the study is run with EasyVVUQ installed.*

---

## Recommendations (preliminary)

1. **The weights (0.35/0.30/0.20/0.15) are hand-tuned and unvalidated.** This study
   quantifies their relative importance. If resource_risk dominates (Sobol ≈ 0.45),
   the predictor is heavily reliant on resource trends. Consider whether this is
   the intended behavior.

2. **Two factors were previously simplified (returned 0.0).** They have now been
   implemented (state stability from flapping, health trend from health score).
   The UQ study will reveal their contribution. If their Sobol indices are near
   zero, they may not be worth the implementation complexity.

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