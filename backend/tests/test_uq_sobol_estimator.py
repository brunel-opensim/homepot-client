"""Tests for the centred Saltelli estimator used by the MCSampler UQ studies.

Pure numpy: builds the same Saltelli layout EasyVVUQ uses (base matrices
M2 = A and M1 = B, and N_i = A with column i taken from B) without importing
EasyVVUQ, so it runs in CI.
"""

from typing import Callable, Tuple

import numpy as np
import pytest

from uq.common.sobol import first_order_centred, total_order_jansen

ISHIGAMI_S1 = np.array([0.3139, 0.4424, 0.0])
ISHIGAMI_ST = np.array([0.5576, 0.4424, 0.2437])


def _ishigami(x: np.ndarray) -> np.ndarray:
    return (
        np.sin(x[:, 0])
        + 7.0 * np.sin(x[:, 1]) ** 2
        + 0.1 * x[:, 2] ** 4 * np.sin(x[:, 0])
    )


def _indices(
    f: Callable[[np.ndarray], np.ndarray],
    n: int = 50_000,
    seed: int = 0,
    shift: float = 0.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """Return (S1, ST) for ``f + shift`` from a random Saltelli plan."""
    rng = np.random.default_rng(seed)
    a = rng.uniform(-np.pi, np.pi, size=(n, 3))
    b = rng.uniform(-np.pi, np.pi, size=(n, 3))
    f_m2 = f(a) + shift
    f_m1 = f(b) + shift
    s1: list = []
    st: list = []
    for i in range(3):
        ab = a.copy()
        ab[:, i] = b[:, i]
        f_ni = f(ab) + shift
        s1.append(float(first_order_centred(f_m2, f_m1, f_ni)))
        st.append(float(total_order_jansen(f_m2, f_m1, f_ni)))
    return np.array(s1), np.array(st)


def test_recovers_ishigami_indices() -> None:
    """The estimators reproduce the known Ishigami indices."""
    s1, st = _indices(_ishigami)
    assert s1 == pytest.approx(ISHIGAMI_S1, abs=0.03)
    assert st == pytest.approx(ISHIGAMI_ST, abs=0.03)


@pytest.mark.parametrize("shift", [0.85, 100.0, -1000.0])
def test_first_order_is_shift_invariant(shift: float) -> None:
    """Adding a constant to the output does not change the indices.

    EasyVVUQ's uncentred ``_first_order`` fails this: at a +100 shift it gives
    S1(x1) of about -0.56 instead of 0.31.
    """
    base_s1, base_st = _indices(_ishigami, n=5_000, seed=1)
    s1, st = _indices(_ishigami, n=5_000, seed=1, shift=shift)
    assert s1 == pytest.approx(base_s1, abs=1e-9)
    assert st == pytest.approx(base_st, abs=1e-9)


def test_step_output_with_large_mean() -> None:
    """A near-constant step output (like a Gate B score near 1) is handled.

    Only x1 matters, so S1(x1) and ST(x1) are 1 and the others 0.
    """

    def step(x: np.ndarray) -> np.ndarray:
        return (6.0 + (x[:, 0] > -2.6)) / 7.0  # passes about 91% of the time

    s1, st = _indices(step, n=20_000, seed=2)
    assert s1 == pytest.approx([1.0, 0.0, 0.0], abs=0.08)
    assert st == pytest.approx([1.0, 0.0, 0.0], abs=0.08)


def test_constant_output_gives_zero() -> None:
    """Zero variance yields zero indices, not a division error."""
    s1, st = _indices(lambda x: np.full(len(x), 0.8), n=100)
    assert s1 == pytest.approx([0.0, 0.0, 0.0])
    assert st == pytest.approx([0.0, 0.0, 0.0])


def test_reference_evaluate_rounds_integer_inputs() -> None:
    """The reference check casts inputs the same way as uq/common/runner.py."""
    from uq.common.reference_sobol import evaluate

    seen = []

    class _Detector:
        def check_anomaly(self, metrics):  # type: ignore[no-untyped-def]
            seen.append(metrics)
            return float(metrics["consecutive_failures"]), []

    rows = np.array([[91.2, 2.6], [10.0, 3.4]])
    scores = evaluate(_Detector(), ["cpu_percent", "consecutive_failures"], rows)
    assert scores.tolist() == [3.0, 3.0]
    assert seen[0] == {"cpu_percent": 91.2, "consecutive_failures": 3}
    assert isinstance(seen[1]["consecutive_failures"], int)


def test_reference_study2_high_errors() -> None:
    """Study 2 ``high_errors`` is decided by consecutive_failures alone."""
    pytest.importorskip("chaospy")
    from ai.anomaly_detection import AnomalyDetector
    from uq.common.reference_sobol import load_scenarios, reference_indices

    scenarios, _ = load_scenarios(2)
    res = reference_indices(scenarios["high_errors"], 2_000, 0, AnomalyDetector())
    assert res["sobols_first"]["consecutive_failures"] == pytest.approx(1.0, abs=0.1)
    assert res["sobols_total"]["error_rate"] == pytest.approx(0.0, abs=0.02)
