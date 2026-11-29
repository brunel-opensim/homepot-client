# Study 7 — Context Budget Sensitivity

**Status:** Implemented (not yet executed).  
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
5. [Expected results](#expected-results)
6. [Key questions this study answers](#key-questions-this-study-answers)
7. [Recommendations](#recommendations-preliminary)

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

## Expected results

The study has not yet been executed (EasyVVUQ is not installed in this environment).
Based on the model, the expected behaviour is:

### Context length (expected)

| Stat | Expected value |
|------|---------------|
| Mean | ~1500 (varies with budget and retrieval) |
| Std | ~800 |
| 10th percentile | ~500 (tight budget) |
| 90th percentile | ~3000 (generous budget) |

### Sobol indices (expected)

The context model has these relationships:
- `context_budget` directly caps total → high Sobol for context_length
- `n_results` and `chunk_size` determine doc_context_chars → high Sobol
- `max_distance` filters chunks → moderate Sobol

| Parameter | Expected Sobol (context_length) | Expected Sobol (chunks_retrieved) |
|-----------|--------------------------------|----------------------------------|
| `context_budget` | ~0.30 (caps the total) | ~0.00 (doesn't affect retrieval) |
| `chunk_size` | ~0.25 (larger chunks = more chars) | ~0.00 (doesn't affect count) |
| `n_results` | ~0.25 (more chunks = more chars) | ~0.60 (directly determines count) |
| `max_distance` | ~0.15 (filters chunks) | ~0.35 (filters chunks) |

### Key questions this study answers

1. **Which parameter dominates context size?** If context_budget has the highest Sobol, the cap is the binding constraint. If n_results/chunk_size dominate, retrieval is the driver.

2. **Is the default context_budget (1000) too tight?** If most samples hit the cap, the budget is binding and may be starving the LLM of information.

3. **How sensitive is retrieval to max_distance?** If max_distance has low Sobol, the relevance cutoff isn't doing much work — consider tightening it.

4. **What's the latency impact of larger chunks?** If chunk_size has high Sobol for build_ms, larger chunks slow down context assembly.

---

## Key findings (to be populated after execution)

*This section will be filled in once the study is run with EasyVVUQ installed.*

---

## Recommendations (preliminary)

1. **The mock LLM isolates Stage 1.** For a complete picture, run Phase B with a real LLM to measure response latency and token count. But Phase A gives 80% of the insight at 1% of the cost.

2. **context_budget is the primary lever.** It caps total context. If the study shows it's binding (most samples hit the cap), consider raising it for cloud providers with large windows.

3. **chunk_size and n_results interact.** Larger chunks with fewer results may be more efficient than small chunks with many results. The Sobol indices will reveal which matters more.

4. **max_distance is a relevance filter.** If it has low Sobol, the cutoff isn't filtering much — either the docs are all relevant (good) or the cutoff is too loose (wasteful).

5. **For a more realistic study**, the model should account for the actual doc corpus (number of available chunks, their sizes). The current model assumes uniform chunks. A future enhancement could sample from real doc statistics.
