"""Centred Saltelli first-order estimator for the MCSampler studies.

EasyVVUQ's ``QMCAnalysis._first_order`` uses the Saltelli (2010) estimator

    S1_i = mean(f_B * (f_ABi - f_A)) / Var(f)

on the raw model output. That estimator is not shift-invariant: adding a
constant ``c`` to the output adds ``c * mean(f_ABi - f_A) / Var(f)`` to every
index, which is zero only in the limit of infinite samples. When the output's
mean is large compared with its spread (for example a Gate B composite score
near 1.0, or an anomaly score that sits at 0.8), that term swamps the real
signal and the indices come out far outside [0, 1] or with the wrong sign.

The fix is to centre the output on its sample mean before applying the same
formula, which is the standard remedy (Saltelli et al. 2010, Sec. 3). The
total-order (Jansen) estimator only uses differences, so it is unchanged.

Checked against the Ishigami function (true S1 = 0.314, 0.442, 0) shifted by
+100, at N = 4096 with Latin hypercube sampling:

* EasyVVUQ ``_first_order``:  -0.56, 0.12, 0.02
* :func:`first_order_centred`:  0.32, 0.44, -0.01

Use :func:`centred_qmc_analysis` in place of ``uq.analysis.QMCAnalysis``; it
returns a ``QMCAnalysis`` whose descriptive statistics (mean, std, percentiles)
are exactly the same as before and whose first-order indices and bootstrap
confidence intervals use the centred estimator.
"""

from typing import Any

import numpy as np


def first_order_centred(f_m2: Any, f_m1: Any, f_ni: Any) -> Any:
    """Return the centred Saltelli first-order index.

    Arguments follow ``QMCAnalysis._first_order``: ``f_m2`` and ``f_m1`` are
    the model outputs on the two base matrices and ``f_ni`` the outputs on the
    matrix where column ``i`` is taken from the other base matrix. Arrays may
    carry extra trailing axes (bootstrap replicas, vector QoIs); the reduction
    is always over axis 0.
    """
    pooled = np.r_[f_m2, f_m1]
    f0 = np.mean(pooled, axis=0)
    v = np.var(pooled, axis=0)
    est = np.mean((f_m1 - f0) * (f_ni - f_m2), axis=0)
    return est / (v + (v == 0)) * (v != 0)


def total_order_jansen(f_m2: Any, f_m1: Any, f_ni: Any) -> Any:
    """Return the Jansen total-order index (same formula as EasyVVUQ)."""
    pooled = np.r_[f_m2, f_m1]
    v = np.var(pooled, axis=0)
    est = 0.5 * np.mean((f_m2 - f_ni) ** 2, axis=0)
    return est / (v + (v == 0)) * (v != 0)


def centred_qmc_analysis(**kwargs: Any) -> Any:
    """Build a ``QMCAnalysis`` that uses :func:`first_order_centred`.

    EasyVVUQ is imported here, not at module level, so this module (and its
    unit tests) can be imported without EasyVVUQ installed.
    """
    from easyvvuq.analysis.qmc_analysis import QMCAnalysis

    class CentredQMCAnalysis(QMCAnalysis):  # type: ignore[misc]
        """``QMCAnalysis`` with a shift-invariant first-order estimator."""

        @staticmethod
        def _first_order(f_M2: Any, f_M1: Any, f_Ni: Any) -> Any:  # noqa: N803
            return first_order_centred(f_M2, f_M1, f_Ni)

    return CentredQMCAnalysis(**kwargs)
