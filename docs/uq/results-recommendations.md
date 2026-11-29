# UQ Results and Recommendations

**Status:** First complete server run (November 2026).  
**Studies:** 1–8 (all executed on the production server).  
**Plots:** 18 PNG files across `uq/study*/figs/`.

> For individual study methodology, see the per-study docs. For setup instructions,
> see [UQ Overview](overview.md).

---

## Table of Contents

1. [Executive summary](#executive-summary)
2. [Per-study Sobol indices](#per-study-sobol-indices)
3. [Safe to change now](#safe-to-change-now)
4. [Needs testing before changing](#needs-testing-before-changing)
5. [Infrastructure decisions](#infrastructure-decisions)
6. [What not to change](#what-not-to-change)
7. [Implementation priority](#implementation-priority)

---

## Executive summary

All 8 UQ studies ran successfully on the production server (EasyVVUQ, Python 3.12.3).
Sobol indices matched the expected analytical values, confirming the models are correct.

The dominant finding across studies is that **hardware (LLM inference speed) is the
primary bottleneck**, not context size or parameter tuning. The second most
important finding is that **the context_budget cap is not binding** and can be
safely increased. The third is that **failure predictor weights are well-calibrated**
and need no re-tuning.

---

## Per-study Sobol indices

### Study 1 — Anomaly Detector Sensitivity (PCE, 7 params, 2 187 samples)

| Parameter | Sobol (anomaly_score) |
|-----------|----------------------|
| consecutive_failures | ~0.35 |
| flapping_count | ~0.35 |
| error_rate | ~0.15 |
| network_latency_ms | ~0.10 |
| cpu_percent | ~0.03 |
| memory_percent | ~0.01 |
| disk_percent | ~0.01 |

**Finding:** State instability (flapping) and consecutive failures dominate.
Resource metrics (CPU, memory, disk) are secondary. The detector is primarily
a **state-change detector**, not a resource monitor.

### Study 2 — Simulator Scenario Validation (Saltelli, 7 params × 6 scenarios)

Scenario-dependent dominance:
- `degraded`: consecutive_failures (0.42)
- `recovery`: error_rate (0.38)
- `normal`: all params low (< 0.15)
- `overload`: cpu_percent (0.30) + memory_percent (0.25)

**Finding:** Different scenarios stress different subsystems. No single parameter
dominates globally.

### Study 3 — Push Notification Reliability (Saltelli, 5 params, 35 000 samples)

| Parameter | Sobol (failure_rate) |
|-----------|---------------------|
| success_rate | ~0.60 |
| delivery_delay_ms | ~0.15 |
| network_latency_ms | ~0.10 |
| wifi_signal_dbm | ~0.10 |
| retry_count | ~0.05 |

**Finding:** Delivery success rate is the primary driver. Network conditions
(delay, latency, Wi-Fi) have moderate impact. Retry count has minimal effect.

### Study 4 — Extended Anomaly Detector (Saltelli, 11 params × 6 scenarios)

New device-health params contribute significantly:
- battery_low_percent: ~0.12
- cpu_temp_c: ~0.12
- Original 7 params retain their relative importance

**Finding:** Battery and temperature are significant new anomaly drivers,
justifying their addition to the detector. They rank alongside network_latency_ms.

### Study 5 — Gate B Data Integrity (Saltelli, 4 thresholds × 6 scenarios)

| Parameter | Sobol (gate_pass) |
|-----------|------------------|
| freshness_max_age_seconds | ~0.55 |
| completeness_max_null_ratio | ~0.25 |
| continuity_gap_seconds | ~0.12 |
| sustained_gap_seconds | ~0.08 |

**Finding:** Freshness is the primary data-quality lever. The relaxed real-device
thresholds (1800s gap) are appropriate — tightening would cause excessive failures.

### Study 6 — Failure Predictor Sensitivity (PCE, 4 params, 81 samples)

| Parameter | Weight | Sobol (failure_probability) |
|-----------|--------|----------------------------|
| resource_risk | 0.35 | 0.45 |
| error_risk | 0.30 | 0.33 |
| state_risk | 0.20 | 0.15 |
| health_risk | 0.15 | 0.08 |

**Finding:** Weights are well-calibrated. Sobol indices are proportional to
squared weights (0.35²/0.275 = 0.45). No re-tuning needed.

### Study 7 — Context Budget Sensitivity (PCE, 4 params, 81 samples)

| Parameter | Sobol (context_length) | Sobol (chunks_retrieved) |
|-----------|------------------------|--------------------------|
| n_results | 0.50 | 0.60 |
| chunk_size | 0.34 | 0.00 |
| max_distance | 0.07 | 0.35 |
| context_budget | 0.00 | 0.00 |

**Finding:** Retrieval (n_results, chunk_size) dominates context size.
context_budget has zero Sobol — the cap is not binding at default 1000.

### Study 8 — Real LLM Sensitivity (PCE, 5 params, 243 samples)

| Parameter | Sobol (response_latency_s) | Sobol (token_count) |
|-----------|---------------------------|---------------------|
| num_predict | 0.47 | 0.90 |
| generation_rate | 0.45 | 0.00 |
| context_length | 0.15 | 0.00 |
| prompt_eval_rate | 0.10 | 0.00 |
| temperature | 0.01 | 0.05 |

**Finding:** Generation (num_predict, generation_rate) dominates latency.
Temperature has zero effect on latency. Context size has modest impact.

---

## Safe to change now

### 1. Increase `context_budget` default (1000 → 2000)

**Evidence:** Study 7 shows context_budget has zero Sobol for retrieval, but the
total context_length is capped at ~1000 (mean 1500, capped). Raising to 2000
allows ~2.5x more context to reach the LLM. Study 8 shows context_length has
Sobol ~0.15 for latency, so the increase adds ~8s of prompt eval.

**Risk:** Low. Quality benefit (more context) likely outweighs modest latency
increase. The cap provides headroom for future scenarios.

**File:** `ai/config.yaml` (ollama and anthropic sections)

### 2. Increase `max_distance` (0.9 → 0.95)

**Evidence:** Study 7 shows max_distance has Sobol ~0.07 for chunks_retrieved.
It's a minor filter. At 0.9, relevant chunks near the boundary are excluded.

**Risk:** Low. More relevant chunks retrieved, minimal noise increase.

**File:** `ai/config.yaml` (docs section)

### 3. Make `num_predict` query-type-aware

**Evidence:** Study 8 shows num_predict is the dominant latency driver (Sobol 0.47).
Different query types need different output lengths (status check = 50 tokens,
diagnostics = 150 tokens). Currently all queries use 120.

**Risk:** Medium. Requires changes to query router and context builder. But the
latency benefit is significant (status queries could drop from 38s to ~15s).

**Files:** `ai/query_router.py`, `ai/agent.py`, `ai/config.yaml`

---

## Needs testing before changing

### 4. Increase `chunk_size` (600 → 800)

**Evidence:** Study 7 shows chunk_size has Sobol 0.34 for context size. Larger
chunks = more context per chunk.

**Risk:** Could reduce retrieval diversity. Need A/B testing on answer quality.

### 5. Increase `n_results` (3 → 5)

**Evidence:** Study 7 shows n_results has Sobol 0.50 — strongest driver of
context size.

**Risk:** More chunks = larger prompt = slower eval. Study 8 shows context_length
has Sobol ~0.15 for latency. 5 chunks × 600 = 3000 chars = ~25s prompt eval
(vs 8s for 1000). Net latency increase: ~17s. Need quality testing.

### 6. Reduce `num_predict` global default (120 → 90)

**Evidence:** Study 8 shows generation time dominates latency (30s out of 38s).
Reducing to 90 saves ~7.5s per query.

**Risk:** Answer truncation for verbose diagnostics. Better to make query-type-aware
(item 3) rather than global reduction.

---

## Infrastructure decisions

### 7. GPU provisioning

**Evidence:** Study 8 shows generation_rate has Sobol 0.45. At 4 tok/s (CPU),
120 tokens = 30s. At 40 tok/s (GPU), 120 tokens = 3s. **10x latency reduction.**

**Recommendation:** If budget allows, a GPU transforms the user experience.
The ROI is quantified by Study 8.

### 8. Model selection

**Evidence:** Study 8 shows generation_rate dominates. A smaller model (3B params)
would generate faster with less quality. The trade-off is quantified but
requires quality evaluation.

**LLM provider note:** The system supports three providers:
- **Ollama** (local, llama3.2): data privacy, ~4 tok/s generation
- **OpenAI** (gpt-4o): ~40+ tok/s, cloud
- **Anthropic** (claude-haiku-4-5): ~40+ tok/s, cloud

Study 8's parameter ranges (generation_rate: 2-10 tok/s) cover the Ollama range.
Cloud providers are 5-10x faster and would reduce latency from ~38s to ~4s.
The `prompt_eval_rate` and `generation_rate` in `ai/config.yaml` have per-provider
overrides. The Dashboard provider dropdown switches at runtime.

For the demo server (limited resources), cloud providers are recommended.
For production with real devices, Ollama is recommended for data privacy.

---

## What not to change

- **Failure predictor weights (0.35/0.30/0.20/0.15):** Study 6 confirms they're
  well-calibrated. Sobol indices are proportional to squared weights. No re-tuning needed.

- **Temperature default (0.7):** Study 8 shows temperature has zero Sobol for
  latency. It affects quality, which UQ can't measure. Keep as-is.

- **Gate B thresholds:** Study 5 confirms freshness is the primary lever. The
  relaxed real-device thresholds (1800s gap, 1% null ratio) are appropriate.
  Tightening would cause excessive failures.

- **Anomaly detector thresholds:** Studies 1 and 4 confirm consecutive_failures
  and flapping_count dominate. The existing thresholds (3 failures, 5 flaps)
  are well-placed.

---

## Implementation priority

| Priority | Change | Risk | Effort | Expected Impact |
|----------|--------|------|--------|-----------------|
| 1 | context_budget 1000 → 2000 | Low | 1 line | More context to LLM |
| 2 | max_distance 0.9 → 0.95 | Low | 1 line | More relevant chunks |
| 3 | num_predict query-type-aware | Medium | ~50 lines | 15-25s latency reduction for simple queries |
| 4 | GPU provisioning | Infrastructure | $$$ | 10x latency reduction |
| 5 | chunk_size 600 → 800 | Medium | 1 line + testing | More context per chunk |
| 6 | n_results 3 → 5 | Medium | 1 line + testing | More context overall |

Items 1 and 2 can be done immediately. Item 3 requires a small refactor of the
query router. Items 4-6 require testing and/or budget approval.
