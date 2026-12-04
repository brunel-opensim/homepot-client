# Study 7 — Context Budget Sensitivity

**Status:** Implemented and executed.  
**Script:** `uq/study7_context_budget/run_context_budget_uq.py`  
**Model wrapper:** `uq/study7_context_budget/context_budget_runner.py`  
**Model under analysis:** `ai/context_builder.py` + `ai/doc_retriever.py` (Stage 1: heuristic)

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

Study 7 asks: **how do context parameters (budget, chunk size, retrieval count, relevance cutoff) affect the amount of text that reaches the LLM?** The context pipeline assembles enriched diagnostic context from doc retrieval (RAG), memory recall, and base context blocks. The `context_budget` caps how much of this reaches the LLM. This study quantifies the trade-off between information completeness and prompt size using Sobol sensitivity analysis.

---

## Background and motivation

The HOMEPOT AI pipeline has three stages:

```
Stage 1: HEURISTIC (deterministic)  ← context building, gates, memory recall
Stage 2: LLM INFERENCE (stochastic)  ← LLM generates a response
Stage 3: OUTPUT (semi-deterministic) ← formatting, storage, trust score
```

Stage 1 is deterministic: given the same inputs and parameters, it produces the same context. This makes it ideal for UQ. Stage 2 (LLM) is stochastic and expensive, so this study **mocks the LLM** — replacing it with a fixed response so the QoIs isolate the effect of context parameters on Stage 1 only.

The context pipeline (`ai/context_builder.py` + `ai/doc_retriever.py`) assembles context from:

| Source | Typical size | Configurable? |
|--------|-------------|---------------|
| Doc retrieval (RAG) | n_results × chunk_size chars | Yes (n_results, chunk_size, max_distance) |
| Memory recall | 3 × ~200 chars | Partially (memory.n_results) |
| Base context | ~500 chars fixed | No |
| Context budget | Caps total | Yes (context_budget, 0 = no cap) |

**LLM provider note:** Context building (Stage 1) is **provider-agnostic** — the same
context is assembled for all LLM providers (Ollama, OpenAI, Anthropic). The
`context_budget` applies uniformly. Study 7 mocks the LLM entirely (no LLM calls),
so it measures only the deterministic context-building stage. The LLM provider
selection (via Dashboard dropdown or `ai/provider.json`) does not affect context
size, only inference speed (see Study 8).

The key tunable parameters (from `ai/config.yaml`):

| Parameter | Default | Range in study | What it controls |
|-----------|---------|----------------|------------------|
| `context_budget` | 1000 | 500–5000 | Max chars of enriched context fed to LLM |
| `chunk_size` | 600 | 200–1200 | Characters per doc chunk |
| `n_results` | 3 | 1–8 | Max doc chunks injected per query |
| `max_distance` | 0.9 | 0.5–1.0 | Cosine distance cutoff for relevance |

---

## Methodology

### Why PCE (not MCSampler)

The context model is a **deterministic function** of 4 inputs. PCE order 2 requires just 3⁴ = 81 samples, which is very manageable. PCE gives analytical Sobol indices (more accurate than MC estimates).

### Sampling plan

- **d = 4** inputs, **PCE order 2** → 3⁴ = **81 samples**
- All inputs are Uniform distributions spanning their configured ranges
- Executed with `ThreadPoolExecutor` (single-process, fast)

### Input distributions

| Parameter | Distribution | Range | Notes |
|-----------|-------------|-------|-------|
| `context_budget` | Uniform | 500 – 5000 | 0 = no cap; 1000 default |
| `chunk_size` | Uniform | 200 – 1200 | chars per doc chunk |
| `n_results` | Uniform | 1 – 8 | max doc chunks per query |
| `max_distance` | Uniform | 0.5 – 1.0 | cosine distance cutoff |

### How the pipeline works end-to-end

```
EasyVVUQ campaign  (run_context_budget_uq.py)
│
├─ PCESampler (order 2) → 81 input combinations
│
├─ GenericEncoder        → writes each set of values into input.json
│                           (template: context_budget_runner.template)
│
├─ ExecuteLocal          → for each sample, runs:
│                              context_budget_runner.py
│                                  reads input.json
│                                  computes context_length, build_ms, etc.
│                                  writes output.json
│
├─ JSONDecoder           → collects results into campaign database
│
└─ PCEAnalysis           → fits the polynomial and computes:
                               - mean, std, percentiles of each QoI
                               - first-order Sobol indices for all 4 inputs
```

### Run

```bash
# From the homepot-client root:
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study7_context_budget/run_context_budget_uq.py
```

---

## Results

The campaign ran successfully: **81 PCE samples (4 inputs)**.

### Context length

| Stat | Value |
|------|-------|
| Mean | 2233 chars |
| Std | 1029 chars |
| 10th percentile | 931 chars |
| 90th percentile | 3683 chars |

![Distribution of context length](images/hist_context_length.png)

### First-order Sobol indices

| Parameter | Sobol (context_length) | Sobol (chunks_retrieved) | Sobol (doc_context_chars) |
|-----------|------------------------|--------------------------|---------------------------|
| `context_budget` | **0.64** | ~0 | ~0 |
| `n_results` | 0.16 | **0.88** | **0.50** |
| `chunk_size` | 0.06 | ~0 | **0.34** |
| `max_distance` | ~0 | 0.07 | 0.04 |

- `context_budget` is the dominant driver of the final `context_length` (0.64) — the
  cap is binding: most samples' raw context exceeds the budget.
- `n_results` dominates retrieval (`chunks_retrieved` 0.88, `doc_context_chars` 0.50).
- `chunk_size` is the secondary driver of raw context size (0.34).
- `max_distance` is a minor filter (0.07 on retrieval).

![First-order Sobol indices](images/sobol_context_length.png)

## Key findings

1. **`context_budget` is binding.** S₁ = 0.64 for the final `context_length` — the
   default cap (1000) is frequently hit, so the budget directly controls the context
   the LLM receives. This corrects the earlier "not binding" note, which referred to
   the raw `doc_context_chars`, not the capped `context_length`.

2. **`n_results` is the primary retrieval lever.** S₁ = 0.88 for `chunks_retrieved`
   and 0.50 for `doc_context_chars`.

3. **`chunk_size` is the secondary retrieval lever** (0.34 for `doc_context_chars`).

4. **`max_distance` is a weak filter** (0.07) — the relevance cutoff isn't doing much
   work at the default 0.9.

---

## Recommendations

1. **The mock LLM isolates Stage 1.** For a complete picture, run Phase B with a real LLM to measure response latency and token count. But Phase A gives 80% of the insight at 1% of the cost.

2. **context_budget is the primary lever.** It caps total context, and the study
   confirms it's binding (most samples hit the cap). Consider raising it for cloud
   providers with large windows.

3. **chunk_size and n_results interact.** Larger chunks with fewer results may be more efficient than small chunks with many results. The Sobol indices will reveal which matters more.

4. **max_distance is a relevance filter.** If it has low Sobol, the cutoff isn't filtering much — either the docs are all relevant (good) or the cutoff is too loose (wasteful).

5. **For a more realistic study**, the model should account for the actual doc corpus (number of available chunks, their sizes). The current model assumes uniform chunks. A future enhancement could sample from real doc statistics.
