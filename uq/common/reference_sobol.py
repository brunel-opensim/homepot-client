r"""In-process Sobol reference check for Studies 2 and 4.

The EasyVVUQ campaigns of Studies 2 and 4 run at ``N_MC = 300``, which leaves
wide bootstrap intervals on some indices. This script recomputes the same
first- and total-order indices with many more samples, calling
``AnomalyDetector.check_anomaly()`` directly instead of through EasyVVUQ, so
that the campaign numbers can be checked. The docs list its output as the
"Reference S1 / ST" column.

Method
------
* Two independent random base matrices ``A`` and ``B`` of ``--n`` rows each
  are drawn from the study's scenario distributions (``scenarios.py``).
* For each input ``i``, ``AB_i`` is ``B`` with column ``i`` taken from ``A``.
  This is the same Saltelli layout ``QMCAnalysis`` uses (``A`` = ``M1``,
  ``B`` = ``M2``, ``AB_i`` = ``N_i``).
* Integer inputs are rounded exactly as ``uq/common/runner.py`` does.
* First-order indices use :func:`uq.common.sobol.first_order_centred` and
  total-order indices :func:`uq.common.sobol.total_order_jansen`, the same
  estimators as the campaigns.

The model is evaluated ``n x (d + 2)`` times per scenario: 180,000 for
Study 2 (7 inputs) and 260,000 for Study 4 (11 inputs) at the default
``--n 20000``.

Run
---
    # From the homepot-client root:
    HOMEPOT_PATH=$(pwd) .venv/bin/python uq/common/reference_sobol.py --study 2
    HOMEPOT_PATH=$(pwd) .venv/bin/python uq/common/reference_sobol.py --study 4 \\
        --output uq/study4_extended/results_reference.json

Only ``chaospy``, ``numpy`` and the ``ai`` package are needed; EasyVVUQ is not.
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List

import numpy as np

_HOMEPOT_PATH = os.environ.get(
    "HOMEPOT_PATH",
    os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../..")),
)
if _HOMEPOT_PATH not in sys.path:
    sys.path.insert(0, _HOMEPOT_PATH)

from uq.common.sobol import first_order_centred, total_order_jansen  # noqa: E402

# Same integer inputs as the Study 2 and Study 4 runner shims.
INT_KEYS = {"flapping_count", "consecutive_failures"}


def load_scenarios(study: int) -> Any:
    """Return ``(SCENARIOS, SCENARIO_ORDER)`` for Study 2 or Study 4."""
    import importlib

    modules = {2: "uq.study2_simulator.scenarios", 4: "uq.study4_extended.scenarios"}
    if study not in modules:
        raise ValueError(f"study must be 2 or 4, not {study}")
    scenarios = importlib.import_module(modules[study])
    return scenarios.SCENARIOS, scenarios.SCENARIO_ORDER


def evaluate(detector: Any, names: List[str], rows: np.ndarray) -> np.ndarray:
    """Return the anomaly score for every row of ``rows``."""
    out = np.empty(len(rows))
    for k, row in enumerate(rows):
        metrics: Dict[str, Any] = {}
        for name, value in zip(names, row):
            metrics[name] = int(round(value)) if name in INT_KEYS else float(value)
        score, _ = detector.check_anomaly(metrics)
        out[k] = score
    return out


def reference_indices(
    vary: Dict[str, Any], n: int, seed: int, detector: Any
) -> Dict[str, Any]:
    """Compute S1 and ST for one scenario with ``n`` rows per base matrix."""
    import chaospy as cp

    names = list(vary)
    joint = cp.J(*vary.values())
    rng_state = np.random.get_state()
    np.random.seed(seed)
    try:
        a = np.atleast_2d(joint.sample(n, rule="random")).T
        b = np.atleast_2d(joint.sample(n, rule="random")).T
    finally:
        np.random.set_state(rng_state)

    f_a = evaluate(detector, names, a)
    f_b = evaluate(detector, names, b)
    s1: Dict[str, float] = {}
    st: Dict[str, float] = {}
    for i, name in enumerate(names):
        ab = b.copy()
        ab[:, i] = a[:, i]
        f_ab = evaluate(detector, names, ab)
        s1[name] = float(first_order_centred(f_b, f_a, f_ab))
        st[name] = float(total_order_jansen(f_b, f_a, f_ab))

    pooled = np.r_[f_a, f_b]
    return {
        "n_per_matrix": n,
        "model_evaluations": n * (len(names) + 2),
        "mean": float(pooled.mean()),
        "std": float(pooled.std()),
        "sobols_first": s1,
        "sobols_total": st,
    }


def main(argv: Any = None) -> int:
    """Run the reference check and print (and optionally save) the indices."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--study", type=int, choices=(2, 4), required=True)
    parser.add_argument("--n", type=int, default=20000, help="rows per base matrix")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--scenarios", nargs="+", help="only these scenarios (default: all)"
    )
    parser.add_argument("--output", help="write the indices to this JSON file")
    args = parser.parse_args(argv)

    from ai.anomaly_detection import AnomalyDetector

    scenarios, order = load_scenarios(args.study)
    selected = args.scenarios or order
    detector = AnomalyDetector()
    results: Dict[str, Any] = {}
    for name in selected:
        # Seed by the scenario's place in SCENARIO_ORDER, so running one
        # scenario on its own gives the same numbers as the full run.
        seed = args.seed + order.index(name)
        res = reference_indices(scenarios[name], args.n, seed, detector)
        results[name] = res
        print(
            f"\n{name}: mean={res['mean']:.3f} std={res['std']:.3f} "
            f"({res['model_evaluations']:,} detector calls)"
        )
        print(f"  {'input':<22} {'S1':>7} {'ST':>7}")
        for inp in res["sobols_first"]:
            print(
                f"  {inp:<22} {res['sobols_first'][inp]:7.3f} "
                f"{res['sobols_total'][inp]:7.3f}"
            )

    if args.output:
        with open(args.output, "w") as fh:
            json.dump(
                {"study": args.study, "seed": args.seed, "scenarios": results},
                fh,
                indent=2,
            )
        print(f"\nSaved {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
