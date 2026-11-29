"""Load validation-gate thresholds from ``ai/config.yaml``.

This module is the bridge between the runtime envelope and the single
configuration file ``ai/config.yaml`` (section ``validation_gates``). The
in-code ``DEFAULT_*`` constants in ``gate_b.py`` / ``gate_c.py`` remain as
fallbacks when a key is missing from the file. Values in ``config.yaml`` are
authoritative -- change thresholds there, not in code.
"""

from typing import Any, Dict

from ..config import load_ai_config
from .gate_b import (
    DEFAULT_COMPLETENESS_MAX_NULL_RATIO,
    DEFAULT_CONNECTIVITY_REQUIRED,
    DEFAULT_CONTINUITY_GAP_SECONDS,
    DEFAULT_FRESHNESS_MAX_AGE_SECONDS,
    DEFAULT_SUSTAINED_GAP_SECONDS,
    DEFAULT_TELEMETRY_CHECKS,
)
from .gate_c import DEFAULT_MAX_CONTEXT_CHARS, DEFAULT_REQUIRED_BLOCKS


def _load_gates_section() -> Dict[str, Any]:
    """Return the ``validation_gates`` dict from config.yaml (empty on error)."""
    return load_ai_config().get("validation_gates", {}) or {}


def gate_b_kwargs() -> Dict[str, Any]:
    """Resolve Gate B thresholds, falling back to the code defaults."""
    section = _load_gates_section().get("gate_b", {}) or {}
    return {
        "freshness_max_age_seconds": section.get(
            "freshness_max_age_seconds", DEFAULT_FRESHNESS_MAX_AGE_SECONDS
        ),
        "continuity_gap_seconds": section.get(
            "continuity_gap_seconds", DEFAULT_CONTINUITY_GAP_SECONDS
        ),
        "sustained_gap_seconds": section.get(
            "sustained_gap_seconds", DEFAULT_SUSTAINED_GAP_SECONDS
        ),
        "completeness_max_null_ratio": section.get(
            "completeness_max_null_ratio", DEFAULT_COMPLETENESS_MAX_NULL_RATIO
        ),
        "telemetry_checks": section.get("telemetry_checks", DEFAULT_TELEMETRY_CHECKS),
        "connectivity_required": section.get(
            "connectivity_required", DEFAULT_CONNECTIVITY_REQUIRED
        ),
    }


def gate_c_kwargs() -> Dict[str, Any]:
    """Resolve Gate C settings, falling back to the code defaults."""
    section = _load_gates_section().get("gate_c", {}) or {}
    return {
        "required_blocks": section.get("required_blocks", DEFAULT_REQUIRED_BLOCKS),
        "max_context_chars": section.get(
            "max_context_chars", DEFAULT_MAX_CONTEXT_CHARS
        ),
    }


def gate_weights() -> Dict[str, float]:
    """Resolve gate weights from config.yaml, falling back to paper defaults."""
    section = _load_gates_section()
    weights = section.get("gate_weights", {}) or {}
    return {
        "gate_a": weights.get("gate_a", 2.0),
        "gate_b": weights.get("gate_b", 1.5),
        "gate_c": weights.get("gate_c", 0.5),
        "gate_d": weights.get("gate_d", 1.0),
        "gate_e": weights.get("gate_e", 1.5),
    }


def window_seconds() -> int:
    """Resolve the evaluation window (seconds) from config.yaml."""
    section = _load_gates_section()
    return int(section.get("window_seconds", 24 * 3600))


def build_envelope_from_config() -> Any:
    """Build the canonical envelope configured from ``ai/config.yaml``.

    Returns a ``ValidationEnvelope`` with Gate B/C thresholds resolved from the
    config file. Imported lazily to avoid a circular import with ``envelope.py``.
    """
    from .envelope import build_default_envelope

    kwargs = {**gate_b_kwargs(), **gate_c_kwargs()}
    return build_default_envelope(**kwargs)


def build_fleet_summary_envelope_from_config() -> Any:
    """Build the reduced fleet-summary envelope from ``ai/config.yaml``.

    Uses the same Gate B/C thresholds as the canonical envelope, but Gate B
    observes connectivity only and skips telemetry integrity checks.
    """
    from .envelope import build_fleet_summary_envelope

    kwargs = {**gate_b_kwargs(), **gate_c_kwargs()}
    return build_fleet_summary_envelope(**kwargs)
