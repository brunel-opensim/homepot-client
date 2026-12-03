# Study 1 — Anomaly Detector Sensitivity Analysis

**Status:** Implemented and executed.  
**Script:** `uq/study1_anomaly/run_anomaly_uq.py`  
**Model wrapper:** `uq/study1_anomaly/anomaly_runner.py`  
**Model under analysis:** `ai/anomaly_detection.py`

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

Study 1 asks: **do the hand-tuned weights and thresholds in
`AnomalyDetector.check_anomaly()` reflect the intended relative importance of the
seven device metrics?** It quantifies, via Polynomial Chaos Expansion and Sobol
sensitivity indices, which metrics actually drive the anomaly score across the
realistic range of device states — and whether any metric is redundant (invisible to
the score) or dominant (overwhelming the others).

---

## Background and motivation

The `AnomalyDetector` class in `ai/anomaly_detection.py`
is responsible for deciding whether a device is behaving abnormally. It is called
by the AI API layer and its score directly influences what alerts operators see.

The detector reads seven metrics from a device and computes a score between 0.0
(normal) and 1.0 (critical anomaly). Each metric triggers a fixed score addition only
when it crosses its threshold:

| Metric | Threshold | Score added if triggered |
|---|---|---|
| `consecutive_failures` | ≥ 3 health check failures | **+0.80** |
| `flapping_count` | > 5 state changes/hr | **+0.60** |
| `error_rate` | > 5% | **+0.50** |
| `network_latency_ms` | > 200ms | **+0.40** |
| `cpu_percent` | > 90% | **+0.20** |
| `memory_percent` | > 90% | **+0.20** |
| `disk_percent` | > 90% | **+0.20** |

The score is capped at 1.0. These weights were written by hand and never validated.
The key questions are:

1. **Do the weights reflect the intended relative importance of the metrics?**
2. **Which metrics actually drive the score across the realistic range of device states?**
3. **Is the detector reading its configuration correctly?**

---

## Methodology

### Polynomial Chaos Expansion (PCE) — a plain-language explanation

Running a model thousands of times at randomly chosen inputs (brute-force Monte Carlo)
would answer these questions, but is slow and statistically inefficient. **Polynomial
Chaos Expansion (PCE)** is a smarter alternative: it runs the model at a specific,
mathematically optimal set of points, then fits a polynomial approximation to the
relationship between inputs and the output. From this polynomial, it can compute
statistical summaries analytically — no further model runs needed.

Think of it as fitting a curve to experimental data. Instead of measuring your system
at thousands of random conditions, you measure it at a carefully chosen set that allows
the best possible curve to be fitted with the fewest points.

With 7 inputs and polynomial order 2, EasyVVUQ's PCE sampler selects **2 187 sample
points**. Each point is a specific combination of values for all seven metrics. The
`AnomalyDetector` is run once at each point. The PCE fitting and statistical analysis
then take milliseconds.

The campaign is orchestrated by `run_anomaly_uq.py` using the following EasyVVUQ
components:

- `PCESampler` — generates the 2 187 input combinations
- `GenericEncoder` — writes each combination to `input.json` using `anomaly_runner.template`
- `ExecuteLocal` — runs `anomaly_runner.py` once per sample,
  which imports `AnomalyDetector` from `ai/anomaly_detection.py`
  and writes the result to `output.json`
- `JSONDecoder` — collects results into the campaign database
- `PCEAnalysis` — fits the polynomial and computes statistics

### Sobol Sensitivity Indices — a plain-language explanation

The Sobol first-order sensitivity index for a parameter answers the question: *"If I
vary only this one parameter — holding everything else constant — what fraction of the
total variability in the output is that responsible for?"*

An index of 0.450 for `consecutive_failures` means: ~45% of all the variation in anomaly
scores, across all realistic device states, is caused by variation in
`consecutive_failures` alone. An index of ~0.000 for `cpu_percent` means: CPU usage
is effectively invisible to the detector in this study — see the fire-probability
discussion in [Results](#results) for why a metric can be invisible either because it
almost never fires or because it is swamped by higher-weight signals.

A parameter with an index near zero is effectively invisible to the detector — you
could change it significantly and the score would barely move. A parameter with an
index near 1.0 almost entirely controls the outcome.

### Input distributions

Each metric is given a probability distribution that defines the range of values it
can take across the sample space. The choice of distribution and range directly affects
which parameters appear sensitive in the Sobol analysis.

**Why Uniform?** Uniform distributions are used here because there is no prior fleet
telemetry to fit against. A Uniform distribution is the maximum-entropy (most agnostic)
choice: it assigns equal probability to all values in the range and ensures the
Sobol rankings reflect the *model's structure*, not assumptions about real usage.
This is standard practice for an initial sensitivity study.

**Uniform may not be appropriate in production.** Once real telemetry is available,
better-informed distributions should be fitted:

| Parameter | More suitable production distribution | Reason |
|---|---|---|
| `cpu_percent`, `memory_percent` | Truncated Normal or Beta | Most devices cluster around a typical operating point |
| `network_latency_ms` | Log-Normal | Right-skewed; most devices are fast, with a long tail of slow/degraded links |
| `error_rate` | Beta(α, β) fitted to observed rates | Bounded [0,1]; shape depends on fleet characteristics |
| `flapping_count`, `consecutive_failures` | Poisson or negative-Binomial | Count data with heavier tails than Uniform |

Switching distributions would shift the absolute Sobol values but the *ranking* of
which parameters matter most is expected to be stable.

**How the range affects results — the P(fires) formula.**  
For a `Uniform(a, b)` input with a binary threshold check at value $T$:

$$P(\text{fires}) = \frac{b - T}{b - a}$$

Both extremes collapse the Sobol index toward zero:

- **Fires rarely (~0%)** → the metric almost never changes the score → Sobol ≈ 0
- **Fires almost always (~100%)** → the metric adds a near-constant offset to every score → variance ≈ 0 → Sobol ≈ 0

The ideal is a P(fires) somewhere in the middle. The ranges below were chosen with
this in mind:

| Parameter | Distribution | Range | Threshold | P(fires) | Rationale |
|---|---|---|---|---|---|
| `cpu_percent` | Uniform | 5% – 100% | 90% | ~11% | Wide range so healthy devices (5–80%) dominate; fires only in the tail |
| `memory_percent` | Uniform | 10% – 100% | 90% | ~11% | Same rationale as CPU |
| `disk_percent` | Uniform | 10% – 100% | 90% | ~11% | Same rationale as CPU |
| `error_rate` | Uniform | 0 – 20% | 5% | ~75% | Narrowed from 0–50% for more realistic device scenarios; fires in 3/4 of samples |
| `network_latency_ms` | Uniform | 10ms – 500ms | 200ms | ~61% | Narrowed from 10–1000ms; covers realistic production range |
| `flapping_count` | Uniform | 0 – 10 per hr | 5 | ~50% | Balanced; fires half the time |
| `consecutive_failures` | Uniform | 0 – 10 | 3 | ~70% | Narrowed from 0–15 for more realistic outage scenarios |

These are defined in `run_anomaly_uq.py` in the `vary` dictionary.

### How the pipeline works end-to-end

```
EasyVVUQ campaign  (run_anomaly_uq.py)
│
├─ PCESampler          → 2 187 input combinations
│
├─ GenericEncoder      → writes each set of values into input.json
│                         (template: anomaly_runner.template)
│
├─ ExecuteLocal        → for each sample, runs:
│                           anomaly_runner.py
│                               reads input.json
│                               calls AnomalyDetector.check_anomaly()
│                                 (ai/anomaly_detection.py)
│                               writes output.json
│                                 {"anomaly_score": 0.xx, "num_anomalies": N}
│
├─ JSONDecoder         → reads output.json, stores results in campaign database
│
└─ PCEAnalysis         → fits polynomial, computes:
                            - mean, std, percentiles of anomaly_score
                            - first-order Sobol indices for all 7 inputs
```

---

## Results

The campaign ran successfully: **2 187 samples, all completed**.

### Statistical summary of the anomaly score

| Statistic | Value | What it means |
|---|---|---|
| Mean | **0.735** | The *average* score across all 2 187 device states sampled |
| Standard deviation | **0.134** | How much the score *varies* around that average |
| Median | **0.775** | Half of device states score above this |
| 10th percentile | **0.537** | 90% of device states score *above* 0.54 |
| 90th percentile | **0.855** | Only 10% of device states score above 0.86 |

To put these numbers in plain terms: sampling 2 187 device states across the full
range of CPU loads, error rates, and health-check outcomes, the detector scores:

- The **average** device at **0.735 out of 1.0**
- **Half** of device states at **0.78 or higher** (median 0.775)
- **10%** of device states at **0.86 or higher** (90th percentile 0.855)

The score distribution is skewed high, but it is **not saturated at the 1.0 cap**:
the mean (0.735) sits well below the maximum, and the 10th percentile (0.537) shows
a substantial fraction of lower-scoring states. Alert-fatigue risk remains, but it
is a question of threshold placement rather than "everything is already critical".

![Distribution of anomaly scores across PCE sample space](images/hist_anomaly_score.png)

### First-order Sobol sensitivity indices

Recall that a Sobol index answers: *"If I vary only this metric — leaving all others
fixed — what fraction of the total variability in anomaly scores does it account for?"*
An index of 1.0 would mean that metric alone determines all possible score variation;
an index of 0.0 means the metric is completely invisible to the detector.

| Parameter | Sobol index | Share of variance | Plain-English interpretation |
|---|---|---|---|
| `consecutive_failures` | **0.450** | **~45%** | The single most decisive metric. Fires in ~70% of samples and carries the highest weight (+0.80). |
| `error_rate` | **0.137** | **~14%** | Second-most influential. Fires in ~75% of samples and adds +0.50. |
| `network_latency_ms` | **0.100** | **~10%** | Moderate influence. Fires in ~61% of samples at the 200ms threshold. |
| `flapping_count` | **0.072** | **~7%** | Moderate influence. Fires in ~50% of samples. |
| `cpu_percent` | **~0.000** | **~0%** | Effectively invisible. Fires in only ~11% of samples. |
| `memory_percent` | **~0.000** | **~0%** | Same as CPU. |
| `disk_percent` | **~0.000** | **~0%** | Same as CPU. |

> These results reflect the detector after [Recommendation A](#) was applied, run with
> the calibrated input ranges.

![Anomaly score: Sobol sensitivity indices (PCE order 2)](images/sobol_anomaly_score.png)

The first-order indices sum to **~76%**. The remaining ~24% comes from *interaction
effects* — combinations of metrics that jointly push the score.

### Why are cpu/memory/disk invisible, but error_rate isn't?

A Sobol index measures how much of the *variance* in the output is explained by
varying a single parameter. Variance requires some outputs to be high and some to be
low. A metric contributes variance only when it is sometimes *on* and sometimes *off*.

The three resource metrics (`cpu_percent`, `memory_percent`, `disk_percent`) sit in a
**dead zone**: their 90% thresholds fire in only ~11% of samples (P(fires) =
(100 − 90) / (100 − 5) ≈ 10.5% for CPU). They are almost never the deciding factor,
so their Sobol indices collapse to zero — not because they are irrelevant, but
because the threshold is so high they rarely trigger.

`error_rate`, by contrast, fires in ~75% of samples (Uniform 0–20% against a 5%
threshold). That is high but not saturated: the remaining ~25% of states where it is
*off* create real score variance, so `error_rate` retains a meaningful Sobol index
(0.137). The earlier "saturation paradox" characterisation — that `error_rate` was
statistically invisible because it "always" fired — does not hold for the current
ranges: at 75% firing probability there is still enough variance for `error_rate` to
be the second-most-important driver.

A well-calibrated detector should keep fire probabilities away from both 0% and 100%
for the metrics it wants to matter. The resource metrics are too far toward 0%; that
is what Recommendations B and C address.

### A second finding: two silent configuration bugs (now fixed)

During analysis, the anomalously low Sobol index for `network_latency_ms` (0.042
despite a substantial weight of +0.40) prompted inspection of
`ai/anomaly_detection.py` lines 38–39. The code was loading two thresholds using
**different dictionary keys** than the ones present in `ai/config.yaml`:

| Key in `config.yaml` | Key the code was looking for | Effect |
|---|---|---|
| `network_latency_ms: 200` | `"max_latency_ms"` — **not found** | Fell back to hardcoded **500ms** |
| `error_rate: 0.05` | `"max_error_rate"` — **not found** | Fell back to hardcoded **0.05** |

**[Recommendation A](#) has been
implemented** — both keys are now corrected. The latency threshold is now read
correctly from `config.yaml` as 200ms (down from the erroneous 500ms default).
The effect is clearly visible in the updated Sobol indices: `network_latency_ms`
rises from 0.042 (pre-fix) to 0.100, confirming that the config file is now wired to
the running system.

---

## Key findings

### 1. One metric dominates the detector

`consecutive_failures` alone explains ~45% of all score variance. The three hardware
resource metrics combined explain only **~0%** of variance (they fire in only ~11% of
samples, so the score is driven almost entirely by the stability signals before the
resource checks get a chance to matter). The resource checks are nearly invisible to
the scoring system at the current 90% thresholds across the calibrated input space.

- A device running at **95% CPU, 92% memory, 88% disk simultaneously** scores
  **0.60** (three × 0.20). This is below a typical "critical" alert threshold.
- A device that has **failed three health checks in a row** scores **0.80**
  immediately, regardless of its resource usage.
- A device at **95% CPU with no other issues** scores only **0.20** — effectively
  invisible to the alerting system.

This may or may not match operational intent. Consecutive health check failures are
a strong signal of device unavailability. But extremely high CPU or memory usage
for extended periods is also operationally significant. The current weights make
availability the only thing that matters.

### 2. The 90% resource thresholds are effectively dead zones

At 90% CPU/memory/disk thresholds, these checks fire in only ~11% of samples. In
most realistic device states, they never fire. Lowering the thresholds (or raising
the weights) would make them contribute meaningfully.

### 3. Error rate is the second driver, not a saturated constant

`error_rate` (Sobol 0.137) is the second-most-important driver, behind only
`consecutive_failures`. Its +0.50 weight, combined with a ~75% firing probability,
gives it real — though secondary — influence. It is not the "invisible always-on
offset" that earlier analysis suggested, and the score distribution (mean 0.735,
10th percentile 0.537) is no longer saturated at the 1.0 cap.

### 4. Config/code misalignment was detectable only by UQ

The config key bugs found during this study would not be caught by unit tests that
mock the config reading, or by integration tests that only check a small number of
hand-picked input combinations. The bug was only visible because the UQ analysis
showed a lower-than-expected Sobol index for `network_latency_ms`, which prompted
a detailed code inspection.

---

## Recommendations

### Recommendation A — Fix the config key bugs *(Implemented)*

The two mismatched config keys in `ai/anomaly_detection.py` have been corrected:

- `"max_latency_ms"` → `"network_latency_ms"` (matches `config.yaml` key)
- `"max_error_rate"` → `"error_rate"` (matches `config.yaml` key)

This ensures that changes to `ai/config.yaml` are actually reflected in the
running system.

### Recommendation B — Lower resource-metric thresholds

Lower the CPU, memory, and disk thresholds from 90% to a more operationally
meaningful level (e.g. 80%) so that resource pressure fires in a larger fraction
of realistic device states and contributes to score variance. This can be done
solely via `ai/config.yaml` without touching the scoring code.

### Recommendation C — Rebalance the weights

The +0.80 weight for `consecutive_failures` is approximately 4× the resource
weights. Consider whether this extreme dominance reflects operational intent.
A more balanced weighting (e.g. +0.50 / +0.30 / +0.20 tiers) would give each
category a fairer share of score variance.

### Recommendation D — Re-run after production telemetry is available

Replace the Uniform input distributions with distributions fitted to observed
fleet telemetry. This will give production-accurate Sobol indices and may reveal
additional imbalances in the current weight structure.
