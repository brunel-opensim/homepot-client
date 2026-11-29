"""Thin model wrapper for EasyVVUQ — Real LLM Sensitivity study (Phase B).

EasyVVUQ runs this script once per sample, each time in an isolated working
directory that already contains a populated ``input.json`` file.  The script:

1. Reads ``input.json`` (written by EasyVVUQ's GenericEncoder).
2. Computes a simplified LLM inference model that captures the key
   relationships between LLM parameters and response latency/token count.
3. Writes the QoIs to ``output.json`` (parsed by EasyVVUQ's JSONDecoder).

The model simulates Stage 2 (LLM inference) of the HOMEPOT AI pipeline.
It captures:

- Prompt evaluation: context_length / prompt_eval_rate (tok/s)
- Token generation: num_predict / generation_rate (tok/s)
- Total latency: prompt_eval_time + generation_time
- Token count: min(num_predict, model_max_tokens)
- Temperature: affects output variability (simulated via a seeded PRNG)

This is a deterministic model — no real LLM calls, no database, no randomness
(the PRNG is seeded from the input parameters for reproducibility).

Usage (normally invoked automatically by EasyVVUQ, but also runnable manually):

    HOMEPOT_PATH=/path/to/homepot-client python llm_sensitivity_runner.py

``HOMEPOT_PATH`` defaults to two directories above this script's location
(i.e. the homepot-client root).
"""

import json
import logging
import os
import sys

logging.basicConfig(level=logging.WARNING)

# ---------------------------------------------------------------------------
# Locate the homepot-client root
# ---------------------------------------------------------------------------
_HOMEPOT_PATH = os.environ.get(
    "HOMEPOT_PATH", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
)
if _HOMEPOT_PATH not in sys.path:
    sys.path.insert(0, _HOMEPOT_PATH)

# ---------------------------------------------------------------------------
# Read sample inputs written by EasyVVUQ's GenericEncoder
# ---------------------------------------------------------------------------
with open("input.json") as fh:
    params = json.load(fh)

# GenericEncoder injects an "outfile" key — remove it before scoring
params.pop("outfile", None)

temperature = float(params["temperature"])
num_predict = float(params["num_predict"])
context_length = float(params["context_length"])
prompt_eval_rate = float(params["prompt_eval_rate"])
generation_rate = float(params["generation_rate"])

# ---------------------------------------------------------------------------
# Run the model (simplified LLM inference pipeline)
# ---------------------------------------------------------------------------

# Prompt evaluation time: context_length (chars) / 4 (chars per token) / rate
# Typical Ollama: ~30 tok/s prompt eval on CPU
prompt_tokens = context_length / 4.0
prompt_eval_time_s = prompt_tokens / prompt_eval_rate if prompt_eval_rate > 0 else 0.0

# Token generation time: num_predict / generation_rate
# Typical Ollama: ~4 tok/s generation on CPU
generation_time_s = num_predict / generation_rate if generation_rate > 0 else 0.0

# Total latency
response_latency_s = prompt_eval_time_s + generation_time_s

# Token count: capped by num_predict (model generates up to this many)
token_count = int(num_predict)

# Response length (chars): ~4 chars per token
response_length_chars = token_count * 4

# Temperature effect: higher temperature → more variable output length
# Simulate with a deterministic pseudo-random factor (seeded from params)
# This captures the real-world observation that temperature affects output
# length slightly (higher temp → slightly longer, more diverse responses)
seed = int((temperature * 1000 + num_predict + context_length) % 100000)
variability_factor = 1.0 + (seed % 100) / 1000.0 * temperature
response_length_chars = int(response_length_chars * variability_factor)

# ---------------------------------------------------------------------------
# Write QoIs for EasyVVUQ's JSONDecoder
# ---------------------------------------------------------------------------
output = {
    "response_latency_s": round(response_latency_s, 3),
    "token_count": float(token_count),
    "response_length_chars": float(response_length_chars),
    "prompt_eval_time_s": round(prompt_eval_time_s, 3),
    "generation_time_s": round(generation_time_s, 3),
}

with open("output.json", "w") as fh:
    json.dump(output, fh)

print(
    f"latency={response_latency_s:.2f}s  tokens={token_count}  "
    f"prompt_eval={prompt_eval_time_s:.2f}s  gen={generation_time_s:.2f}s"
)
