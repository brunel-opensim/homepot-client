# Study 8 — Real LLM Sensitivity (Phase B)

**Status:** Implemented and executed.  
**Script:** `uq/study8_llm_sensitivity/run_llm_sensitivity_uq.py`  
**Model wrapper:** `uq/study8_llm_sensitivity/llm_sensitivity_runner.py`  
**Model under analysis:** `ai/agent.py` + `ai/llm.py` (Stage 2: LLM inference)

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

Study 8 asks: **how do LLM parameters (temperature, output token cap, context size, inference rates) affect response latency and token count?** This is Phase B of the AI pipeline UQ analysis — Study 7 (Phase A) mocked the LLM to isolate context parameters. Study 8 uses a **simulated LLM model** to quantify the inference stage's sensitivity to its own parameters.

---

## Background and motivation

The HOMEPOT AI pipeline has three stages:

```
Stage 1: HEURISTIC (deterministic)  ← context building, gates, memory recall
Stage 2: LLM INFERENCE (stochastic)  ← LLM generates a response
Stage 3: OUTPUT (semi-deterministic) ← formatting, storage, trust score
```

Study 7 (Phase A) mocked the LLM to measure Stage 1. Study 8 (Phase B) simulates Stage 2 to measure how LLM parameters affect:
- Response latency (the dominant user-facing metric)
- Token count (affects cost and truncation)
- Response length (affects information completeness)

The LLM pipeline (`ai/agent.py`, `ai/llm.py`) generates responses from context. Key parameters from `ai/config.yaml`:

| Parameter | Default | What it controls |
|-----------|---------|------------------|
| `temperature` | 0.7 | Randomness of output (0 = deterministic, 1 = creative) |
| `num_predict` | 120 | Max output tokens (caps generation time) |
| `context_length` | ~1000 chars | Input context size (from Study 7) |
| `prompt_eval_rate` | ~30 tok/s | How fast the LLM evaluates the prompt (CPU) |
| `generation_rate` | ~4 tok/s | How fast the LLM generates tokens (CPU) |

Typical latency breakdown:

| Provider | Prompt eval (tok/s) | Generation (tok/s) | 120-token answer |
|----------|-------------------|-------------------|------------------|
| Ollama (CPU, llama3.2) | ~30 | ~4 | ~38s |
| OpenAI (gpt-4o) | ~100+ | ~40+ | ~4s |
| Anthropic (claude-haiku) | ~100+ | ~40+ | ~4s |

The study uses Ollama CPU rates as defaults (worst case). Cloud providers are
5-10x faster. The `prompt_eval_rate` and `generation_rate` parameters span
the full range (10-60 and 2-10 tok/s) to cover all providers.

**LLM provider note:** The system supports three providers (configured in
`ai/config.yaml`, switchable via Dashboard dropdown or `ai/provider.json`):
- **Ollama** (local): data privacy, slow (~4 tok/s)
- **OpenAI** (gpt-4o): fast (~40 tok/s), cloud
- **Anthropic** (claude-haiku-4-5): fast (~40 tok/s), cloud

Study 8's parameter ranges cover all three. The `temperature` and `num_predict`
settings have per-provider overrides in `ai/config.yaml` (all start from the
same baseline for fair comparison).

---

## Methodology

### Why PCE (not MCSampler)

The LLM model is a **deterministic function** of 5 inputs. PCE order 2 requires 3⁵ = 243 samples, which is manageable. PCE gives analytical Sobol indices.

### Sampling plan

- **d = 5** inputs, **PCE order 2** → 3⁵ = **243 samples**
- All inputs are Uniform distributions spanning their configured ranges
- Executed with `ThreadPoolExecutor` (single-process, fast)

### Input distributions

| Parameter | Distribution | Range | Notes |
|-----------|-------------|-------|-------|
| `temperature` | Uniform | 0.0 – 1.0 | 0 = deterministic, 1 = creative |
| `num_predict` | Uniform | 50 – 500 | output token cap |
| `context_length` | Uniform | 500 – 3000 | input context chars (from Study 7) |
| `prompt_eval_rate` | Uniform | provider-dependent | tok/s; default (ollama) 10–60, fast providers 100–300 |
| `generation_rate` | Uniform | provider-dependent | tok/s; default (ollama) 2–10, fast providers 40–100 |

The two inference-rate ranges are **provider-dependent**. Set `STUDY8_PROVIDER`
to `ollama` (default, llama3.2 on CPU), `openai` (gpt-4o), or `anthropic`
(claude-haiku). The default `ollama` ranges reflect slow CPU inference (~30 tok/s
prompt eval, ~4 tok/s generation); the cloud providers are ~5–10x faster.

### How the pipeline works end-to-end

```
EasyVVUQ campaign  (run_llm_sensitivity_uq.py)
│
├─ PCESampler (order 2) → 243 input combinations
│
├─ GenericEncoder        → writes each set of values into input.json
│                           (template: llm_sensitivity_runner.template)
│
├─ ExecuteLocal          → for each sample, runs:
│                              llm_sensitivity_runner.py
│                                  reads input.json
│                                  computes latency, tokens, etc.
│                                  writes output.json
│
├─ JSONDecoder           → collects results into campaign database
│
└─ PCEAnalysis           → fits the polynomial and computes:
                               - mean, std, percentiles of each QoI
                               - first-order Sobol indices for all 5 inputs
```

### Run

```bash
# From the homepot-client root (default provider: ollama):
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study8_llm_sensitivity/run_llm_sensitivity_uq.py

# Simulate a fast cloud provider instead of slow local llama3.2:
STUDY8_PROVIDER=anthropic HOMEPOT_PATH=$(pwd) \
  .venv/bin/python uq/study8_llm_sensitivity/run_llm_sensitivity_uq.py
```

`STUDY8_PROVIDER` is recorded in `results.json` under `metadata.provider` so the
output can be attributed to a provider.

---

## Results

The campaign ran successfully: **243 PCE samples (5 inputs)** with
`STUDY8_PROVIDER=anthropic` (fast cloud rates).

### Response latency

| Stat | Value |
|------|-------|
| Mean | 6.60s |
| Std | 2.67s |
| 10th percentile | 3.35s |
| 90th percentile | 10.22s |

![Distribution of response latency](images/hist_response_latency.png)

With Anthropic rates the mean latency is ~6.6s (prompt eval ~2.4s + generation ~4.2s),
roughly 10× faster than the Ollama-CPU baseline (~70s) the earlier run assumed.

### First-order Sobol indices

| Parameter | Sobol (response_latency_s) | Sobol (token_count) |
|-----------|----------------------------|---------------------|
| `temperature` | ~0 | ~0 |
| `num_predict` | **0.55** | **1.00** |
| `context_length` | 0.14 | ~0 |
| `prompt_eval_rate` | 0.08 | ~0 |
| `generation_rate` | **0.18** | ~0 |

- `num_predict` dominates both latency (0.55) and token count (1.00) — the output
  token cap is the primary lever.
- `generation_rate` is second for latency (0.18): hardware matters, but less than
  output length.
- `context_length` (0.14) and `prompt_eval_rate` (0.08) affect prompt-eval time
  (0.59 / 0.35 respectively) but contribute little to *total* latency because
  generation dominates.
- `temperature` has no effect on latency or token count.

![First-order Sobol indices](images/sobol_response_latency.png)

---

## Key findings

1. **`num_predict` is the primary latency lever.** S₁ = 0.55 for latency and 1.00 for
   token count — the output token cap controls both.

2. **`generation_rate` is the second driver.** S₁ = 0.18 for latency: faster hardware
   (GPU / cloud) reduces latency, but less than shortening the output.

3. **`temperature` is free.** Near-zero Sobol for latency and token count — it can be
   tuned for quality without performance impact.

4. **Context size has a modest latency cost.** `context_length` contributes 0.14 to
   latency (via prompt eval), so the Study 7 context budget can grow without much
   latency penalty.

---

## Recommendations

1. **`num_predict` is the primary latency lever.** At Anthropic rates (~40+ tok/s),
   the 120-token default generates in ~3s; reducing it for simple queries (status
   checks) would cut that further. Consider making it configurable per query type.

2. **Generation rate drives hardware investment.** At ~4 tok/s (Ollama CPU) a
   120-token answer takes ~30s; a GPU/cloud provider cuts this ~5–10×. The study
   quantifies the ROI.

3. **Temperature is free.** If temperature has near-zero Sobol for latency, it can be tuned for quality without performance impact.

4. **Context length has modest impact.** Prompt eval is ~8s for 1000 chars. Even at 3000 chars, it's ~25s. The generation time (30s) dominates. This means Study 7's context budget can be increased without major latency impact.

5. **For a more realistic study**, the model should account for the actual LLM's tokenization (not just chars/4). A future enhancement could use the real tokenizer.

6. **Phase C (future): End-to-end study** would vary all parameters across all stages (context + LLM) to find the global optimum.
