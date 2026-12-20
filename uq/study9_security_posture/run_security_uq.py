r"""Study 9: security posture sensitivity (EasyVVUQ MCSampler / QMCAnalysis).

Question: how reliably, and how fast, does HOMEPOT turn a device's security
posture into the right alert level, and which settings decide it?

Model: the real ``AnomalyDetector`` and the real level rules
(``ai/anomaly_levels.py``), replayed through the agent -> telemetry -> scan
timing for a fixed fleet of 200 devices per scenario. See
``security_model.py`` and ``docs/uq/study9-security-posture.md``.

Steps
-----
1. Baseline: every scenario (including ``silent``) at the shipped settings,
   for the live scan and for a scan that scores every stored posture key.
   Saved to ``results_baseline.json``.
2. Sampler check: the same sampler and Sobol estimator on the Ishigami
   function, whose indices are known exactly. The run stops if they are off.
3. One EasyVVUQ campaign per scenario. 13 settings vary (``PARAM_RANGES``);
   Saltelli plan, ``N_MC x (13 + 2)`` samples per scenario.
4. First- and total-order Sobol indices with 95% bootstrap intervals for the
   QoIs that vary in that scenario. Saved to ``results_<scenario>.json``.
5. Invariant checks over every sample (the verification part of VVUQ):
   compromised devices always reach Level 3, every unsafe device reaches
   Level 2+ when all stored keys are scored, and scoring more keys never
   lowers the alarm rate.

Why ``rule="latin_hypercube"`` and not ``"sobol"``
-------------------------------------------------
``MCSampler`` draws one sequence of ``2 x N_MC`` points and splits it into the
two Saltelli matrices. With the Sobol sequence the two halves are strongly
correlated (up to +/-0.99 per input), which breaks the Saltelli estimator: on
Ishigami it gives S1(x1) = 0.05-0.09 instead of 0.314. Latin hypercube halves
are uncorrelated and reproduce the exact indices (step 2 checks this).

Run
---
    HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \\
      /home/demouser/easyvvuq/.venv/bin/python \\
      uq/study9_security_posture/run_security_uq.py

``STUDY9_N_MC`` (default 512) sets the Saltelli base size;
``STUDY9_WORKERS`` (default 4) the parallel runs.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from shutil import rmtree
import sys

try:
    import chaospy as cp
    import easyvvuq as uq
except ImportError as exc:
    print(
        "\nERROR: Could not import easyvvuq or chaospy.\n"
        "  Use the EasyVVUQ venv Python (see uq/README.md).\n",
        file=sys.stderr,
    )
    raise exc

import numpy as np

STUDY_DIR = os.path.dirname(os.path.abspath(__file__))
HOMEPOT_ROOT = os.environ.get(
    "HOMEPOT_PATH", os.path.abspath(os.path.join(STUDY_DIR, "..", ".."))
)
if HOMEPOT_ROOT not in sys.path:
    sys.path.insert(0, HOMEPOT_ROOT)
os.environ.setdefault("HOMEPOT_PATH", HOMEPOT_ROOT)

from uq.common.results_export import save_results_json  # noqa: E402
from uq.common.sobol import centred_qmc_analysis  # noqa: E402
from uq.study9_security_posture.security_model import (  # noqa: E402
    PARAM_ORDER,
    PARAM_RANGES,
    QOI_COLUMNS,
    SCENARIOS,
    baseline_table,
    default_parameters,
)

FIGS_DIR = os.path.join(STUDY_DIR, "figs")
RUNNER_SCRIPT = os.path.join(STUDY_DIR, "security_runner.py")
TEMPLATE_FILE = os.path.join(STUDY_DIR, "security_runner.template")
os.makedirs(FIGS_DIR, exist_ok=True)

N_MC = int(os.environ.get("STUDY9_N_MC", "512"))
SAMPLING_RULE = "latin_hypercube"
WORKERS = int(os.environ.get("STUDY9_WORKERS", "4"))

#: QoIs analysed per scenario: only those that can vary there. A QoI that is
#: constant in a scenario has no variance to split, so Sobol is undefined.
ANALYSED_QOIS = {
    "healthy": ["alarm_rate_controls_ok_live"],
    # alarm_rate_controls_ok_live is 1.0 for every sample here (see baseline).
    "linux_no_av": ["mean_minutes_to_alarm_live"],
    # missed_rate_full is 0 for every sample (checked as an invariant).
    "one_control_off": ["missed_rate_live", "mean_minutes_to_alarm_live"],
    "layered": ["p_critical_live", "mean_minutes_to_alarm_live"],
    "compromised": ["mean_minutes_to_alarm_live"],
}
CAMPAIGN_SCENARIOS = [s for s in SCENARIOS if s in ANALYSED_QOIS]

print(f"[INFO] Homepot root: {HOMEPOT_ROOT}")
print(
    f"[INFO] N_MC={N_MC}, {len(PARAM_ORDER)} params -> "
    f"{N_MC * (len(PARAM_ORDER) + 2)} samples per scenario"
)

# ---------------------------------------------------------------------------
# 1. Baseline at the shipped settings
# ---------------------------------------------------------------------------
defaults = default_parameters()
for name, value in defaults.items():
    low, high = PARAM_RANGES[name]
    if not low <= value <= high:
        raise SystemExit(
            f"Shipped value {name}={value} is outside the study range "
            f"[{low}, {high}]; update PARAM_RANGES in security_model.py"
        )
baseline = baseline_table()
with open(os.path.join(STUDY_DIR, "results_baseline.json"), "w") as fh:
    json.dump({"defaults": defaults, "baseline": baseline}, fh, indent=2)

print("\n" + "=" * 88)
print("BASELINE AT SHIPPED SETTINGS (live scan | all stored keys scored)")
print("=" * 88)
print(
    f"{'Scenario':<16}{'alarm':>12}{'critical':>12}{'missed':>12}"
    f"{'alarm, ok':>12}{'minutes':>14}"
)


def _pair(row: dict, qoi: str, fmt: str = "{:.2f}") -> str:
    """Format a QoI as ``live|full``."""
    return f"{fmt.format(row[qoi + '_live'])}|{fmt.format(row[qoi + '_full'])}"


for s in SCENARIOS:
    b = baseline[s]
    print(
        f"{s:<16}{_pair(b, 'p_alarm'):>12}{_pair(b, 'p_critical'):>12}"
        f"{_pair(b, 'missed_rate'):>12}{_pair(b, 'alarm_rate_controls_ok'):>12}"
        f"{_pair(b, 'mean_minutes_to_alarm', '{:.0f}'):>14}"
    )

# ---------------------------------------------------------------------------
# 2. Sampler check on the Ishigami function (exact indices known)
# ---------------------------------------------------------------------------
ISHIGAMI_S1 = [0.3139, 0.4424, 0.0]
ISHIGAMI_ST = [0.5576, 0.4424, 0.2437]
ISHIGAMI_TOLERANCE = 0.1


def _ishigami_check(n_mc: int) -> dict:
    """Run the study's sampler and estimator on Ishigami; return the errors.

    The function is also evaluated shifted by +100, which must not change the
    indices: this catches both a bad sampling rule and a first-order estimator
    that is not shift-invariant (see ``uq/common/sobol.py``).
    """
    from easyvvuq.analysis.qmc_analysis import QMCAnalysis

    from uq.common.sobol import first_order_centred, total_order_jansen

    ish_vary = {f"x{i}": cp.Uniform(-np.pi, np.pi) for i in range(3)}
    ish = uq.sampling.MCSampler(
        vary=ish_vary, n_mc_samples=n_mc, rule=SAMPLING_RULE, seed=42
    )
    x = np.asarray(ish.xi_mc)
    y = (
        np.sin(x[:, 0])
        + 7.0 * np.sin(x[:, 1]) ** 2
        + 0.1 * x[:, 2] ** 4 * np.sin(x[:, 0])
    ).reshape(-1, 1)
    error = 0.0
    s1: list = []
    st: list = []
    for shift in (0.0, 100.0):
        f_m2, f_m1, f_ni = QMCAnalysis._separate_output_values(y + shift, 3, n_mc)
        s1 = [float(first_order_centred(f_m2, f_m1, f_ni[:, j])[0]) for j in range(3)]
        st = [float(total_order_jansen(f_m2, f_m1, f_ni[:, j])[0]) for j in range(3)]
        error = max(
            error,
            max(abs(a - b) for a, b in zip(s1, ISHIGAMI_S1)),
            max(abs(a - b) for a, b in zip(st, ISHIGAMI_ST)),
        )
    return {"rule": SAMPLING_RULE, "n_mc": n_mc, "s1": s1, "st": st, "max_error": error}


#: Ishigami is cheap (pure numpy), so it uses a large N: the check tests the
#: sampling rule and estimator, not this study's N (see the bootstrap CIs).
ISHIGAMI_N_MC = 4096
ishigami = _ishigami_check(ISHIGAMI_N_MC)
print(
    f"\n[CHECK] Ishigami (and Ishigami + 100) with rule={SAMPLING_RULE}, "
    f"N={ISHIGAMI_N_MC}: "
    f"S1={[round(v, 2) for v in ishigami['s1']]} (exact {ISHIGAMI_S1}), "
    f"ST={[round(v, 2) for v in ishigami['st']]} (exact {ISHIGAMI_ST})"
)
if ishigami["max_error"] > ISHIGAMI_TOLERANCE:
    raise SystemExit(
        f"Sampler check failed: max error {ishigami['max_error']:.3f} > "
        f"{ISHIGAMI_TOLERANCE}. Sobol indices from this sampler are not reliable."
    )

# ---------------------------------------------------------------------------
# 3-5. Campaigns
# ---------------------------------------------------------------------------
params: dict = {
    name: {"type": "float", "min": low, "max": high, "default": defaults[name]}
    for name, (low, high) in PARAM_RANGES.items()
}
params["scenario"] = {"type": "string", "default": "healthy"}
params["outfile"] = {"type": "string", "default": "output.json"}

vary = {name: cp.Uniform(low, high) for name, (low, high) in PARAM_RANGES.items()}

encoder = uq.encoders.GenericEncoder(
    template_fname=TEMPLATE_FILE, delimiter="$", target_filename="input.json"
)
decoder = uq.decoders.JSONDecoder(
    target_filename="output.json", output_columns=QOI_COLUMNS
)

summary: dict = {}
invariant_failures: list[str] = []

for scenario in CAMPAIGN_SCENARIOS:
    work_dir = os.path.join(STUDY_DIR, f"campaign_{scenario}")
    if os.path.exists(work_dir):
        rmtree(work_dir)
    os.makedirs(work_dir)

    actions = uq.actions.Actions(
        uq.actions.CreateRunDirectory(root=work_dir, flatten=True),
        uq.actions.Encode(encoder),
        uq.actions.ExecuteLocal(f"{sys.executable} {RUNNER_SCRIPT}"),
        uq.actions.Decode(decoder),
    )
    scenario_params = {k: dict(v) for k, v in params.items()}
    scenario_params["scenario"]["default"] = scenario

    campaign = uq.Campaign(
        name=f"security9_{scenario}",
        params=scenario_params,
        actions=actions,
        work_dir=work_dir,
    )
    sampler = uq.sampling.MCSampler(
        vary=vary, n_mc_samples=N_MC, rule=SAMPLING_RULE, seed=42
    )
    campaign.set_sampler(sampler)
    campaign.draw_samples()
    print(f"\n[INFO] {scenario}: running {N_MC * (len(vary) + 2)} samples ...")
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        campaign.execute(pool=pool).collate()

    df = campaign.get_collation_result()

    def col(name: str) -> np.ndarray:
        """Return one collated output column as a flat float array."""
        return np.asarray(df[name].values, dtype=float).flatten()

    # Invariants (must hold for every sampled setting)
    if scenario == "compromised" and np.any(col("missed_rate_live") > 0):
        invariant_failures.append(
            "compromised: a threat or integrity mismatch stayed below Level 3"
        )
    if scenario in {"one_control_off", "layered"} and np.any(
        col("missed_rate_full") > 0
    ):
        invariant_failures.append(
            f"{scenario}: an unsafe device stayed below Level 2 with all keys scored"
        )
    if np.any(col("p_alarm_full") < col("p_alarm_live") - 1e-12):
        invariant_failures.append(
            f"{scenario}: scoring more keys lowered the alarm rate"
        )

    qois = ANALYSED_QOIS[scenario]
    analysis = centred_qmc_analysis(sampler=sampler, qoi_cols=qois)
    campaign.apply_analysis(analysis)
    res = campaign.get_last_analysis()

    entry: dict = {}
    for qoi in qois:
        values = col(qoi)
        first = res.sobols_first(qoi)
        total = res.sobols_total(qoi)
        rows = {}
        for p in PARAM_ORDER:
            f_lo, f_hi = res._get_sobols_first_conf(qoi, p)
            t_lo, t_hi = res._get_sobols_total_conf(qoi, p)
            rows[p] = {
                "first": float(np.atleast_1d(first[p]).flat[0]),
                "first_ci": [
                    float(np.atleast_1d(f_lo).flat[0]),
                    float(np.atleast_1d(f_hi).flat[0]),
                ],
                "total": float(np.atleast_1d(total[p]).flat[0]),
                "total_ci": [
                    float(np.atleast_1d(t_lo).flat[0]),
                    float(np.atleast_1d(t_hi).flat[0]),
                ],
            }
        entry[qoi] = {
            "mean": float(values.mean()),
            "p10": float(np.percentile(values, 10)),
            "p90": float(np.percentile(values, 90)),
            "min": float(values.min()),
            "max": float(values.max()),
            "sobol": rows,
        }
    summary[scenario] = entry
    save_results_json(
        res,
        qoi_cols=qois,
        output_path=os.path.join(STUDY_DIR, f"results_{scenario}.json"),
        metadata={
            "study": 9,
            "scenario": scenario,
            "n_mc": N_MC,
            "rule": SAMPLING_RULE,
        },
    )
    if os.environ.get("KEEP_CAMPAIGN") != "1":
        rmtree(work_dir)

    print(f"{'QoI':<30}{'mean':>8}{'P10':>8}{'P90':>8}   top total-order Sobol")
    for qoi, e in entry.items():
        top = sorted(e["sobol"].items(), key=lambda kv: -kv[1]["total"])[:3]
        tops = ", ".join(f"{p}={v['total']:.2f}" for p, v in top)
        print(f"{qoi:<30}{e['mean']:8.3f}{e['p10']:8.3f}{e['p90']:8.3f}   {tops}")

with open(os.path.join(STUDY_DIR, "results_summary.json"), "w") as fh:
    json.dump(
        {
            "n_mc": N_MC,
            "rule": SAMPLING_RULE,
            "ishigami_check": ishigami,
            "invariant_failures": invariant_failures,
            "scenarios": summary,
        },
        fh,
        indent=2,
    )

print("\n" + "=" * 88)
if invariant_failures:
    print("INVARIANT CHECKS FAILED:")
    for msg in invariant_failures:
        print(f"  - {msg}")
else:
    print("INVARIANT CHECKS PASSED for every sample:")
    print("  - compromised devices always reach Level 3")
    print("  - unsafe devices always reach Level 2+ when all stored keys are scored")
    print("  - scoring every stored key never lowers the alarm rate")

# ---------------------------------------------------------------------------
# Plot: total-order Sobol heatmap (rows = scenario/QoI, columns = settings)
# ---------------------------------------------------------------------------
try:
    import matplotlib.pyplot as plt

    row_labels = [f"{s} / {q}" for s in summary for q in summary[s]]
    matrix = np.array(
        [
            [summary[s][q]["sobol"][p]["total"] for p in PARAM_ORDER]
            for s in summary
            for q in summary[s]
        ]
    )
    fig, ax = plt.subplots(figsize=(14, 0.5 * len(row_labels) + 2.5))
    im = ax.imshow(np.clip(matrix, 0, 1), aspect="auto", cmap="YlOrRd", vmin=0, vmax=1)
    ax.set_xticks(range(len(PARAM_ORDER)))
    ax.set_xticklabels(PARAM_ORDER, rotation=40, ha="right", fontsize=8)
    ax.set_yticks(range(len(row_labels)))
    ax.set_yticklabels(row_labels, fontsize=8)
    for i in range(matrix.shape[0]):
        for j in range(matrix.shape[1]):
            ax.text(
                j,
                i,
                f"{matrix[i, j]:.2f}",
                ha="center",
                va="center",
                fontsize=7,
                color="white" if matrix[i, j] > 0.5 else "black",
            )
    ax.set_title("Study 9: total-order Sobol indices by scenario and QoI")
    plt.colorbar(im, ax=ax, label="Total-order Sobol index")
    plt.tight_layout()
    out = os.path.join(FIGS_DIR, "sobol_total_security.png")
    plt.savefig(out, dpi=150)
    plt.close("all")
    print(f"\n[INFO] Sobol heatmap saved -> {out}")
except ImportError:
    print("\n[INFO] matplotlib not found - skipping plots.")

if invariant_failures:
    sys.exit(1)
