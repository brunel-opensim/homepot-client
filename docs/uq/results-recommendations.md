# UQ Results and Recommendations

**Status:** Re-run with higher Saltelli N_MC and `STUDY8_PROVIDER=anthropic`
(December 2026).  
**Studies:** 1–8 (all executed locally with EasyVVUQ).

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

All 8 UQ studies ran successfully (EasyVVUQ, re-run with higher Saltelli N_MC and
`STUDY8_PROVIDER=anthropic`). The analytical (PCE) studies were confirmed exactly.

The dominant finding is that **cloud providers cut latency ~10×** (Study 8: Anthropic
~6.6s vs the Ollama-CPU baseline ~70s). The second is that **the `context_budget` cap
is binding** (Sobol 0.64 for the final context length) — raising it increases context
and latency, so it is not a free knob. The third is that **failure predictor weights
are well-calibrated** and need no re-tuning.

---

## Per-study Sobol indices

### Study 1 — Anomaly Detector Sensitivity (PCE, 7 params, 2 187 samples)

| Parameter | Sobol (anomaly_score) |
|-----------|----------------------|
| consecutive_failures | 0.45 |
| error_rate | 0.137 |
| network_latency_ms | 0.10 |
| flapping_count | 0.07 |
| cpu_percent | ~0.00 |
| memory_percent | ~0.00 |
| disk_percent | ~0.00 |

**Finding:** Consecutive failures and error rate dominate. Resource metrics
(CPU, memory, disk) are effectively invisible (Sobol ≈ 0). The detector is primarily
a **state-change detector**, not a resource monitor.

### Study 2 — Simulator Scenario Validation (Saltelli, 7 params × 6 scenarios)

Scenario-dependent dominance:
- `degraded`: consecutive_failures (0.37) + flapping_count (0.19)
- `low_memory`: error_rate (1.16)
- `high_errors`: consecutive_failures (0.96)
- `offline`: flapping_count (1.14)
- `healthy` / `high_cpu`: no driver (score constant)

**Finding:** Different scenarios stress different subsystems. No single parameter
dominates globally.

### Study 3 — Push Notification Reliability (Saltelli, 5 params, 35 000 samples)

| Parameter | Sobol (failure_rate) |
|-----------|---------------------|
| wifi_signal_dbm | 0.66 |
| network_latency_ms | 0.32 |
| success_rate | 0.09 |
| num_devices | ~0.00 |
| delivery_delay_ms | ~0.00 |

**Finding:** Network conditions (Wi-Fi signal, latency) are the primary drivers of
`failure_rate`, not the per-device success rate. The network-penalty model degrades
the effective success rate, so weak Wi-Fi and high latency dominate.

### Study 4 — Extended Anomaly Detector (Saltelli, 11 params × 6 scenarios)

- `low_memory`: error_rate (1.11)
- `high_errors`: consecutive_failures (0.24)
- `degraded`: noise (near-constant score, std 0.016)
- New device-health signals add no variance (degraded is saturated)

**Finding:** The extended detector's stability drivers are unchanged. The new
device-health signals do not drive variance in any scenario — `degraded` is already
saturated by the stability signals.

### Study 5 — Gate B Data Integrity (Saltelli, 4 thresholds × 6 scenarios)

| Scenario | Dominant driver | Sobol |
|----------|-----------------|-------|
| gappy | continuity_gap_seconds | 0.93 |
| degraded | freshness_max_age_seconds | 0.46 |
| degraded | continuity_gap_seconds | 0.13 |

**Finding:** Gap tolerance (`continuity_gap_seconds`) is the primary data-quality
lever for gappy data; freshness dominates degraded data. The relaxed real-device
thresholds (1800s gap) are appropriate.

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
| context_budget | 0.64 | ~0 |
| n_results | 0.16 | 0.88 |
| chunk_size | 0.06 | ~0 |
| max_distance | ~0 | 0.07 |

**Finding:** `context_budget` is binding (0.64 of the final `context_length`).
`n_results` (0.88) and `chunk_size` (0.34 for `doc_context_chars`) drive retrieval.
The earlier "not binding" note referred to the raw `doc_context_chars`, not the
capped `context_length`.

### Study 8 — Real LLM Sensitivity (PCE, 5 params, 243 samples)

| Parameter | Sobol (response_latency_s) | Sobol (token_count) |
|-----------|---------------------------|---------------------|
| num_predict | 0.55 | 1.00 |
| generation_rate | 0.18 | ~0 |
| context_length | 0.14 | ~0 |
| prompt_eval_rate | 0.08 | ~0 |
| temperature | ~0 | ~0 |

**Finding:** `num_predict` (0.55) and `generation_rate` (0.18) dominate latency.
Mean latency is ~6.6s with Anthropic (vs ~70s for Ollama-CPU). Temperature has zero
effect on latency.

---

## Safe to change now

### 1. Increase `context_budget` (deliberate trade-off, not free)

**Evidence (corrected):** Study 7 shows `context_budget` **is** binding — Sobol 0.64
of the final `context_length` (the earlier "not binding" note referred to the raw
`doc_context_chars`, not the capped `context_length`). Raising it increases the
context the LLM receives, but also the prompt size and latency.

**Risk:** Medium. More context improves answer quality but adds prompt-eval time.
Treat it as a deliberate knob, not a free win.

**File:** `ai/config.yaml` (ollama and anthropic sections)

### 2. Increase `max_distance` (0.9 → 0.95)

**Evidence:** Study 7 shows max_distance has Sobol ~0.07 for chunks_retrieved.
It's a minor filter. At 0.9, relevant chunks near the boundary are excluded.

**Risk:** Low. More relevant chunks retrieved, minimal noise increase.

**File:** `ai/config.yaml` (docs section)

### 3. Make `num_predict` query-type-aware

**Evidence:** Study 8 shows `num_predict` is the dominant latency driver (Sobol 0.55).
Different query types need different output lengths (status check = 50 tokens,
diagnostics = 150 tokens). Currently all queries use 120.

**Risk:** Medium. Requires changes to query router and context builder. The latency
benefit is largest on slow providers (Ollama-CPU), less on Anthropic (~6.6s mean).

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

- **Anomaly detector thresholds:** Studies 1 and 4 confirm `consecutive_failures`
  dominates, with `error_rate` second. The existing thresholds are well-placed.

---

## Implementation priority

| Priority | Change | Risk | Effort | Expected Impact |
|----------|--------|------|--------|-----------------|
| 1 | num_predict query-type-aware | Medium | ~50 lines | 15-25s latency reduction for simple queries |
| 2 | context_budget increase | Medium | 1 line | More context to LLM (but more latency) |
| 3 | max_distance 0.9 → 0.95 | Low | 1 line | More relevant chunks |
| 4 | GPU / cloud provider | Infrastructure | High cost | ~10x latency reduction |
| 5 | chunk_size 600 → 800 | Medium | 1 line + testing | More context per chunk |
| 6 | n_results 3 → 5 | Medium | 1 line + testing | More context overall |

Items 3 can be done immediately. Items 1-2 require a small refactor and/or a
deliberate latency trade-off. Items 4-6 require testing and/or budget approval.
