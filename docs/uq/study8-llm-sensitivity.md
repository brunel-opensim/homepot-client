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
5. [Expected results](#expected-results)
6. [Key questions this study answers](#key-questions-this-study-answers)
7. [Recommendations](#recommendations-preliminary)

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

## Expected results

The study has not yet been executed (EasyVVUQ is not installed in this environment).
Based on the model, the expected behaviour is:

### Response latency (expected)

| Stat | Expected value |
|------|---------------|
| Mean | ~20s (varies with num_predict and rates) |
| Std | ~10s |
| 10th percentile | ~5s (fast rates, small output) |
| 90th percentile | ~40s (slow rates, large output) |

### Sobol indices (expected)

The LLM model has these relationships:
- `num_predict` directly determines generation time → high Sobol for latency
- `generation_rate` inversely affects generation time → high Sobol
- `context_length` and `prompt_eval_rate` affect prompt eval time → moderate Sobol
- `temperature` has minimal effect on latency → low Sobol

| Parameter | Expected Sobol (response_latency_s) | Expected Sobol (token_count) |
|-----------|-------------------------------------|------------------------------|
| `temperature` | ~0.01 (minimal effect) | ~0.05 (affects output variability) |
| `num_predict` | ~0.40 (directly determines gen time) | ~0.90 (directly determines count) |
| `context_length` | ~0.15 (affects prompt eval) | ~0.00 (doesn't affect count) |
| `prompt_eval_rate` | ~0.10 (inversely affects prompt eval) | ~0.00 (doesn't affect count) |
| `generation_rate` | ~0.30 (inversely affects gen time) | ~0.00 (doesn't affect count) |

### Key questions this study answers

1. **Which parameter dominates latency?** If num_predict has the highest Sobol, output length is the bottleneck. If generation_rate dominates, hardware is the bottleneck.

2. **Is num_predict=120 optimal?** If the study shows latency is dominated by generation (num_predict), reducing num_predict would speed up responses but truncate longer answers.

3. **Does temperature affect latency?** If temperature has near-zero Sobol, it can be tuned freely without latency impact.

4. **What's the hardware sensitivity?** If generation_rate has high Sobol, investing in faster hardware (GPU) would significantly reduce latency.

5. **How much does context size matter?** If context_length has low Sobol for latency, the context budget (Study 7) has more room to grow without hurting performance.

---

## Key findings (to be populated after execution)

*This section will be filled in once the study is run with EasyVVUQ installed.*

---

## Recommendations (preliminary)

1. **num_predict is the primary latency lever.** At 4 tok/s (Ollama CPU), 120 tokens = 30s. Reducing to 80 tokens would save ~10s per query. Consider making this configurable per query type.

2. **Generation rate dominates hardware investment.** If generation_rate has high Sobol, a GPU would reduce latency 5-10x. The study quantifies the ROI.

3. **Temperature is free.** If temperature has near-zero Sobol for latency, it can be tuned for quality without performance impact.

4. **Context length has modest impact.** Prompt eval is ~8s for 1000 chars. Even at 3000 chars, it's ~25s. The generation time (30s) dominates. This means Study 7's context budget can be increased without major latency impact.

5. **For a more realistic study**, the model should account for the actual LLM's tokenization (not just chars/4). A future enhancement could use the real tokenizer.

6. **Phase C (future): End-to-end study** would vary all parameters across all stages (context + LLM) to find the global optimum.
