"""Thin model wrapper for EasyVVUQ — Context Budget study.

EasyVVUQ runs this script once per sample, each time in an isolated working
directory that already contains a populated ``input.json`` file.  The script:

1. Reads ``input.json`` (written by EasyVVUQ's GenericEncoder).
2. Computes a simplified context-building model that captures the key
   relationships between context parameters and the resulting context size.
3. Writes the QoIs to ``output.json`` (parsed by EasyVVUQ's JSONDecoder).

The model simulates the HOMEPOT context pipeline (Stage 1: heuristic) without
requiring a database or LLM.  It captures:

- Doc retrieval: n_results chunks, each ~chunk_size chars, filtered by max_distance
- Memory recall: 3 memories, each ~200 chars
- Base context: fixed overhead (system prompt, device status, etc.)
- Context budget: caps total context chars
- Build time: proportional to chunks retrieved and chunk size

This is a deterministic model — no LLM calls, no database, no randomness.
The mock LLM (which would be called in Stage 2) is replaced by a fixed
response so the QoIs isolate the effect of context parameters on Stage 1.

Usage (normally invoked automatically by EasyVVUQ, but also runnable manually):

    HOMEPOT_PATH=/path/to/homepot-client python context_budget_runner.py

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

context_budget = float(params["context_budget"])
chunk_size = float(params["chunk_size"])
n_results = float(params["n_results"])
max_distance = float(params["max_distance"])

# ---------------------------------------------------------------------------
# Run the model (simplified context-building pipeline)
# ---------------------------------------------------------------------------

# Memory recall: 3 memories, each ~200 chars (config default n_results=3)
MEMORY_COUNT = 3
MEMORY_CHARS_EACH = 200
memory_chars = MEMORY_COUNT * MEMORY_CHARS_EACH

# Base context: system prompt, device status, etc. (fixed overhead)
BASE_CONTEXT_CHARS = 500

# Doc retrieval: n_results chunks, each ~chunk_size chars.
# max_distance filters chunks: higher cutoff = more chunks pass.
# Simulate: fraction of chunks that pass = min(1.0, max_distance / 0.9)
# (0.9 is the default cutoff; chunks with distance <= cutoff pass)
pass_rate = min(1.0, max_distance / 0.9) if max_distance > 0 else 0.0
chunks_retrieved = int(round(n_results * pass_rate))
chunks_retrieved = max(0, min(chunks_retrieved, int(n_results)))

# Each retrieved chunk contributes ~chunk_size chars
doc_context_chars = chunks_retrieved * int(chunk_size)

# Total before budget cap
total_chars = doc_context_chars + memory_chars + BASE_CONTEXT_CHARS

# Apply context budget cap (0 = no cap)
if context_budget > 0:
    total_chars = min(total_chars, int(context_budget))

# Build time (ms): proportional to chunks retrieved and chunk size
# Base overhead: 5ms, per-chunk: 2ms, per-100-chars: 0.5ms
build_time_ms = 5.0 + chunks_retrieved * 2.0 + (chunk_size / 100.0) * 0.5

# ---------------------------------------------------------------------------
# Write QoIs for EasyVVUQ's JSONDecoder
# ---------------------------------------------------------------------------
output = {
    "context_length": float(total_chars),
    "context_build_ms": round(build_time_ms, 2),
    "chunks_retrieved": float(chunks_retrieved),
    "doc_context_chars": float(doc_context_chars),
}

with open("output.json", "w") as fh:
    json.dump(output, fh)

print(
    f"context_length={total_chars}  chunks={chunks_retrieved}  "
    f"build_ms={build_time_ms:.1f}"
)
