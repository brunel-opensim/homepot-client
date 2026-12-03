"""Shared utility for exporting EasyVVUQ analysis results to JSON.

Usage in a campaign script::

    from uq.common.results_export import save_results_json

    results = campaign.get_last_analysis()
    save_results_json(
        results,
        qoi_cols=["failure_probability", "risk_level"],
        output_path=os.path.join(UQ_DIR, "results.json"),
    )
"""

import json
import os
from typing import Any

import numpy as np


def _to_scalar(val: Any) -> Any:
    """Convert a numpy value to a Python scalar."""
    if isinstance(val, (np.ndarray,)):
        val = val.flat[0] if val.size > 0 else 0.0
    try:
        return float(val)
    except (TypeError, ValueError):
        return val


def save_results_json(
    results: Any,
    qoi_cols: list[str],
    output_path: str,
    sobol_qois: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Export Sobol indices and descriptive statistics to a JSON file.

    Parameters
    ----------
    results : AnalysisResults
        The object returned by ``campaign.get_last_analysis()``.
    qoi_cols : list of str
        Quantity-of-interest column names.
    output_path : str
        Path to write the JSON file.
    sobol_qois : list of str, optional
        QoIs for which to compute Sobol indices. Defaults to all qoi_cols.
    metadata : dict, optional
        Extra top-level fields to record in the JSON (e.g. provider, N_MC).
    """
    if sobol_qois is None:
        sobol_qois = qoi_cols

    data: dict[str, Any] = {"qois": {}}
    if metadata:
        data["metadata"] = metadata

    for qoi in qoi_cols:
        entry = {}
        # Descriptive statistics
        for stat in ("mean", "std", "min", "max", "10%", "90%", "median"):
            try:
                val = results.describe(qoi, stat)
                entry[stat] = _to_scalar(val)
            except Exception:
                pass
        data["qois"][qoi] = entry

    # Sobol indices
    data["sobol"] = {}
    for qoi in sobol_qois:
        try:
            sobols = results.sobols_first(qoi)
            sobols_scalar = {k: _to_scalar(v) for k, v in sobols.items()}
            data["sobol"][qoi] = sobols_scalar
        except Exception:
            pass

    # Total-order Sobol (if available)
    data["sobol_total"] = {}
    for qoi in sobol_qois:
        try:
            sobols = results.sobols_total(qoi)
            sobols_scalar = {k: _to_scalar(v) for k, v in sobols.items()}
            data["sobol_total"][qoi] = sobols_scalar
        except Exception:
            pass

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "w") as fh:
        json.dump(data, fh, indent=2)
    print(f"[INFO] Results saved → {output_path}")
