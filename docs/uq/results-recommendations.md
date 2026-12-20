# UQ Results and Recommendations

**Status:** Studies 1 and 6–8 from the December 2026 run (`STUDY8_PROVIDER=anthropic`).
Studies 2, 3, 4, 5 and 9 re-run in December 2026 (#1260) at their default sample
sizes with `rule="latin_hypercube"` and the centred first-order estimator; see
[EasyVVUQ Sampling Methods](easyvvuq-sampling-methods.md).  
**Studies:** 1–9 (all executed locally with EasyVVUQ).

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

All 9 UQ studies ran successfully. The analytical (PCE) studies were confirmed
exactly, and the Saltelli studies were checked against exact or large-sample
reference values (Studies 2, 4, 5) and the Ishigami function (Study 9).

The dominant finding is that **cloud providers cut latency ~10×** (Study 8: Anthropic
~6.6s vs the Ollama-CPU baseline ~70s). The second is that **the `context_budget` cap
is binding** (Sobol 0.64 for the final context length) — raising it increases context
and latency, so it is not a free knob. The third is that **the live security scan
misses several stored posture signals** (Study 9: disk encryption off is never
scored). The fourth is a method finding: EasyVVUQ's `rule="sobol"` and its first-order
formula both give wrong Saltelli indices. With both fixed, several Study 2, 4 and 5
conclusions changed (for example CPU fully explains the `high_cpu` scenario, which
the earlier run reported as zero).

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

### Study 2 — Simulator Scenario Validation (Saltelli, Latin hypercube, 7 params × 6 scenarios, 16 200 samples)

| Scenario | Driver | S1 [95% CI] | ST | Earlier `sobol`-rule S1 |
|----------|--------|-------------|----|-------------------------|
| high_cpu | cpu_percent | 0.89 [0.78, 1.00] | 0.89 | 0.00 |
| low_memory | error_rate | 0.90 [0.72, 1.07] | 0.92 | 1.16 |
| high_errors | consecutive_failures | 0.96 [0.85, 1.07] | 0.96 | 0.96 |
| degraded | consecutive_failures | 0.34 [0.12, 0.51] | 0.97 | 0.37 |
| degraded | flapping_count | 0.08 [0.00, 0.13] | 0.46 | 0.19 |
| offline | flapping_count | 1.17 [0.93, 1.41] | 1.11 | 1.14 |
| healthy | — (score always 0) | 0 | 0 | 0 |

**Finding:** Different scenarios stress different subsystems. The earlier run said
CPU has no effect in `high_cpu`; in fact CPU explains all of that scenario's variance,
but its weight is too low to reach the alert threshold alone. In `degraded` the two
stability signals act together (high ST, low S1) because the score is capped.

### Study 3 — Push Notification Reliability (Saltelli, Latin hypercube, 5 params, 35 000 samples)

| Parameter | Sobol (failure_rate) |
|-----------|---------------------|
| wifi_signal_dbm | 0.62 |
| network_latency_ms | 0.32 |
| success_rate | 0.08 |
| num_devices | ~0.00 |
| delivery_delay_ms | ~0.00 |

**Finding:** Network conditions (Wi-Fi signal, latency) are the primary drivers of
`failure_rate`, not the per-device success rate. The network-penalty model degrades
the effective success rate, so weak Wi-Fi and high latency dominate.

### Study 4 — Extended Anomaly Detector (Saltelli, Latin hypercube, 11 params × 6 scenarios, 23 400 samples)

| Scenario | Driver | S1 [95% CI] | ST | Earlier `sobol`-rule S1 |
|----------|--------|-------------|----|-------------------------|
| high_cpu | cpu_percent | 0.95 [0.83, 1.05] | 0.95 | ≈ 0 |
| low_memory | error_rate | 1.06 [0.87, 1.25] | 0.98 | 1.11 |
| high_errors | consecutive_failures | 0.99 [0.87, 1.10] | 0.99 | 0.24 |
| degraded | (saturated: 0.8 in 99.6% of samples) | not resolved at N_MC = 300 | — | noise |

**Finding:** The extended detector's stability drivers are the same as in Study 2,
and `consecutive_failures` decides `high_errors` completely (the earlier 0.24 was an
artefact). `degraded` is saturated, so it cannot show the new device-health signals;
a 20,000-sample reference (`uq/common/reference_sobol.py`) shows its rare drops
below 0.8 are an interaction of `consecutive_failures` (ST 0.83) and `cpu_temp_c`
(ST 0.67).

### Study 5 — Gate B Data Integrity (Saltelli, Latin hypercube, 4 thresholds × 6 scenarios, 18 000 samples)

| Scenario | Driver | S1 [95% CI] | Exact | Earlier `sobol`-rule S1 |
|----------|--------|-------------|-------|-------------------------|
| gappy | continuity_gap_seconds | 1.24 [1.02, 1.46] | 1 | 0.93 |
| degraded | freshness_max_age_seconds | 0.86 [0.76, 0.95] | 0.86 | 0.46 |
| degraded | continuity_gap_seconds | 0.19 [0.12, 0.26] | 0.14 | 0.13 |

**Finding:** Gap tolerance (`continuity_gap_seconds`) decides gappy data and
freshness decides most of degraded data. The study uses synthetic fleet data, so it
shows where each threshold's boundary sits; it cannot say whether the relaxed
real-device values (1800 s gap, 1% null ratio) are right for real fleets.

### Study 6 — Failure Predictor Sensitivity (PCE, 4 params, 81 samples)

| Parameter | Weight | Sobol (failure_probability) |
|-----------|--------|----------------------------|
| resource_risk | 0.35 | 0.45 |
| error_risk | 0.30 | 0.33 |
| state_risk | 0.20 | 0.15 |
| health_risk | 0.15 | 0.08 |

**Finding:** Each index equals the squared weight over the sum of squared weights
(0.35²/0.275 = 0.45). For a weighted sum of independent, equal-range inputs this
follows from the formula, so it confirms the code, not the choice of weights. The
weights can only be judged against real failure outcomes. The runner now reads the
weights and risk bands from `ai/config.yaml` (#1260); results are unchanged.

### Study 7 — Context Budget Sensitivity (PCE, 4 params, 81 samples)

| Parameter | Sobol (context_length) | Sobol (chunks_retrieved) |
|-----------|------------------------|--------------------------|
| context_budget | 0.64 | ~0 |
| n_results | 0.16 | 0.88 |
| chunk_size | 0.06 | ~0 |
| max_distance | ~0 | 0.07 |

| Parameter | Sobol (doc_context_chars, before the cap) |
|-----------|-------------------------------------------|
| n_results | 0.50 |
| chunk_size | 0.34 |
| max_distance | 0.04 |
| context_budget | ~0 |

**Finding:** `context_budget` is binding (0.64 of the final `context_length`).
`n_results` drives retrieval (0.88 of `chunks_retrieved`) and, with `chunk_size`,
the raw document context before the cap (0.50 and 0.34 of `doc_context_chars`).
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

### Study 9 — Security Posture Sensitivity (Saltelli, Latin hypercube, 13 params × 6 scenarios, 38 400 samples)

| Scenario | Main result |
|----------|-------------|
| one_control_off | 17.5% of unsafe devices stay at Level 0: disk encryption and 8 other stored posture signals are not passed to the detector by the live scan |
| linux_no_av | 100% end at Level 2 for every setting tested |
| compromised | Threats and integrity mismatch always reach Level 3 (median 10 min and 32 min; integrity up to 64 min) |
| layered | Level 3 share 0–90%, set by `sensitivity` and `critical_score` together (ST 0.59 / 0.49 vs S1 0.24 / 0.27) |
| healthy | Alarm rate 0–66%, explained entirely by `os_security_update_max_age_days` |
| silent | A device that reports nothing stays at Level 0 |

**Finding:** The forced Level 3 path is robust. The gaps are in what the scan
passes to the detector, not in the weights. See
[Study 9](study9-security-posture.md) for the recommended fixes.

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

**Evidence:** Study 7 shows chunk_size has Sobol 0.34 for the raw document context
(`doc_context_chars`), but only 0.06 for the final `context_length`, because the
`context_budget` cap binds. Larger chunks only help if the budget is raised too.

**Risk:** Could reduce retrieval diversity. Need A/B testing on answer quality.

### 5. Increase `n_results` (3 → 5)

**Evidence:** Study 7 shows n_results has Sobol 0.50 for the raw document context
(`doc_context_chars`), the strongest driver there, and 0.16 for the final
`context_length`.

**Risk:** More chunks = larger prompt = slower eval. Study 8 shows context_length
has Sobol 0.14 for latency. On the Ollama-CPU rates, 5 chunks × 600 = 3000 chars is
about 25s of prompt eval (vs 8s for 1000), so about 17s more per query; on cloud
rates the increase is much smaller. Need quality testing.

### 6. Reduce `num_predict` global default (120 → 90)

**Evidence:** Study 8 shows `num_predict` is the largest latency driver (Sobol
0.55). On the Ollama-CPU rates generation is about 30s of a 38s query, and reducing
to 90 saves about 7.5s; on cloud rates the saving is under 1s.

**Risk:** Answer truncation for verbose diagnostics. Better to make query-type-aware
(item 3) rather than global reduction.

---

## Infrastructure decisions

### 7. GPU provisioning

**Evidence:** Study 8 shows generation_rate is the second latency driver (Sobol
0.18 on the current cloud-rate run). At 4 tok/s (CPU),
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

- **Failure predictor weights (0.35/0.30/0.20/0.15):** keep them until there is
  labelled failure data to tune against. Study 6 shows the code applies them as
  designed; it cannot show they are the right weights.

- **Temperature default (0.7):** Study 8 shows temperature has zero Sobol for
  latency. It affects quality, which UQ can't measure. Keep as-is.

- **Gate B thresholds:** keep the relaxed real-device values (1800 s gap, 1% null
  ratio) for now. Study 5 shows which threshold decides each kind of bad data, but
  its fleets are synthetic; checking the values needs Gate B results on real device
  telemetry (see `docs/gate-review-real-device.md`).

- **Anomaly detector thresholds:** Studies 1, 2 and 4 confirm `consecutive_failures`
  dominates, with `error_rate` second, and the scenarios separate cleanly at 0.3.
  This supports the current thresholds for the simulated scenarios; it does not test
  them against real device data. The one gap found is CPU: in `high_cpu` the CPU
  check fires about half the time but can never reach 0.3 alone (Study 2,
  recommendation 2).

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
