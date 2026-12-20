# EasyVVUQ Sampling Methods — Sobol vs Latin Hypercube

This page documents a critical finding from **Study 9** (security posture sensitivity,
PR #1259) about EasyVVUQ's `MCSampler` sampling rules, and the implications for
Studies 2, 4, and 5.

---

## 1. Background

EasyVVUQ's `MCSampler` generates the input samples for a Saltelli-based Sobol
sensitivity analysis. The sampler draws a sequence of points and splits it into
two "Saltelli matrices" (commonly called **A** and **B**). These matrices are
used to estimate first-order (S1) and total-order (ST) Sobol indices:

- **S1 (first-order)**: the fraction of output variance caused by a single
  input parameter alone.
- **ST (total-order)**: the fraction caused by a parameter including all its
  interactions with other parameters.

The `rule` parameter of `MCSampler` controls how the sample points are drawn:

| Rule | Description |
|---|---|
| `"sobol"` | Uses a Sobol quasi-random sequence (deterministic, low-discrepancy). |
| `"latin_hypercube"` | Uses Latin hypercube sampling (stratified, random). |

Both are standard sampling methods, and for most purposes they are interchangeable.
However, Study 9 discovered that **they are not interchangeable when used with
EasyVVUQ's Saltelli estimator**.

---

## 2. The problem: Sobol sequence correlation

### 2.1 How EasyVVUQ splits the sample

EasyVVUQ's `MCSampler` draws a **single** sequence of `2 × N_MC` points and
splits it into two halves:

- Matrix **A**: points 1 … N_MC
- Matrix **B**: points N_MC+1 … 2×N_MC

These two matrices should be **statistically independent**. The Saltelli estimator
relies on this independence to compute the conditional expectations that yield
S1 and ST.

### 2.2 What goes wrong with `rule="sobol"`

With the Sobol sequence, the two halves are **not independent**. Because the
Sobol sequence is a deterministic low-discrepancy sequence, the first half (A)
and the second half (B) are **strongly correlated** — up to ±0.99 per input
parameter.

This correlation breaks the Saltelli estimator. The conditional expectations
that Sobol indices depend on are computed from mismatched (correlated) matrices,
producing indices that are systematically wrong.

### 2.3 Evidence: Ishigami function

The Ishigami function is a standard benchmark for sensitivity analysis. Its
true Sobol indices are known analytically:

| Parameter | True S1 | True ST |
|---|---|---|
| x1 | 0.314 | 0.558 |
| x2 | 0.442 | 0.442 |
| x3 | 0.0 | 0.244 |

Study 9's sampler check (step 2 of the run script) runs the same sampler and
estimator on Ishigami and compares against these known values.

| Rule | S1(x1) measured | True S1(x1) | Error |
|---|---|---|---|
| `"sobol"` | 0.05 – 0.09 | 0.314 | ~4× too low |
| `"latin_hypercube"` | 0.31 – 0.32 | 0.314 | ~1% error |

The Sobol rule gives results that are off by a factor of 3–6. The Latin
hypercube rule reproduces the exact indices within sampling noise.

### 2.4 Root cause

The Sobol sequence's property of being "well-distributed" becomes a liability
when split into halves. The sequence is designed to fill the space uniformly
over its full length, but the first half and second half are not independent
samples — they are complementary halves of the same sequence. The Saltelli
estimator, which was designed for independent Monte Carlo samples, cannot
correctly handle this correlation.

Latin hypercube sampling, by contrast, generates each point independently
(stratified sampling), so the two halves are uncorrelated and the estimator
works correctly.

---

### 2.5 A second issue: the first-order estimator is not shift-invariant

Re-running Studies 2, 4 and 5 with Latin hypercube (#1260) showed a second,
separate problem. EasyVVUQ's `QMCAnalysis._first_order` computes

$$S_1^{(i)} = \frac{\operatorname{mean}\big(f_B\,(f_{AB_i} - f_A)\big)}{\operatorname{Var}(f)}$$

on the raw output. Adding a constant $c$ to the output adds
$c\,\operatorname{mean}(f_{AB_i} - f_A)/\operatorname{Var}(f)$, which is zero
only with infinite samples. When the output's mean is large compared with its
spread, this term dominates. Examples from the Latin hypercube re-run before the
fix:

| Case | Mean / std of output | S1 from EasyVVUQ | Correct value |
|---|---|---|---|
| Gate B, `gappy` (only `continuity_gap_seconds` matters) | 0.99 / 0.035 | −1.39 [−4.69, 1.77] | 1 (exact) |
| Gate B, `degraded` (`freshness_max_age_seconds`) | 0.62 / 0.073 | 1.35 [0.28, 2.34] | 0.86 (exact) |
| Ishigami + 100, N = 4096 | 103.5 / 3.7 | −0.56, 0.12, 0.02 | 0.31, 0.44, 0 |

The fix is to centre the output on its sample mean before applying the same
formula (Saltelli et al. 2010). `uq/common/sobol.py` provides
`centred_qmc_analysis()`, a `QMCAnalysis` with only `_first_order` replaced, so
descriptive statistics and bootstrap confidence intervals work as before. The
total-order (Jansen) estimator uses only differences and is unaffected. All
`MCSampler` studies (2, 3, 4, 5, 9) now use it, and Study 9's Ishigami check
also runs on Ishigami + 100 so that a non-centred estimator fails the check.
`backend/tests/test_uq_sobol_estimator.py` pins both properties.

## 3. Impact on existing studies

Only studies that use `MCSampler` together with `QMCAnalysis` (the Saltelli
estimator) can be affected. Studies that use `PCESampler` get their Sobol indices
analytically from the polynomial coefficients, so they never split a sample into
A and B matrices and are not affected.

| Study | Sampler | Rule before #1260 | Affected by the rule? | Action |
|---|---|---|---|---|
| Study 1 (Anomaly) | `PCESampler` (order 2) | n/a | No | None |
| Study 2 (Simulator) | `MCSampler` + `QMCAnalysis` | `sobol` | **Yes** | Re-run with Latin hypercube and the centred estimator (#1260) |
| Study 3 (Push) | `MCSampler` + `QMCAnalysis` | `latin_hypercube` | No | Re-run with the centred estimator (#1260); rule unchanged |
| Study 4 (Extended) | `MCSampler` + `QMCAnalysis` | `sobol` | **Yes** | Re-run with Latin hypercube and the centred estimator (#1260) |
| Study 5 (Gates) | `MCSampler` + `QMCAnalysis` | `sobol` | **Yes** | Re-run with Latin hypercube and the centred estimator (#1260) |
| Study 6 (Failure Predictor) | `PCESampler` (order 2) | n/a | No | None |
| Study 7 (Context Budget) | `PCESampler` (order 2) | n/a | No | None |
| Study 8 (Real LLM) | `PCESampler` (order 2) | n/a | No | None |
| Study 9 (Security Posture) | `MCSampler` + `QMCAnalysis` | `latin_hypercube` | No | Re-run with the centred estimator (#1260); rule unchanged (has its own Ishigami check) |

The "Affected by the rule?" column is about the `rule="sobol"` problem only. The
shift problem in Section 2.5 affects every `MCSampler` study, including
Studies 3 and 9, so all five were re-run with the centred estimator in #1260.

The correlation between the two halves at each affected study's own sample size
(largest absolute correlation over its inputs, `rule="sobol"`) was 0.79 for
Study 2 (d=7, N=300), 0.79 for Study 4 (d=11, N=300) and 0.69 for Study 5
(d=4, N=500). The before/after indices are in each study page.

### How to check

Run the sampler check from Study 9 (step 2) on any study's sampler:

```python
# Ishigami verification
import numpy as np
import chaospy as cp
import easyvvuq as uq

# True Sobol indices for Ishigami
true_s1 = {"x1": 0.314, "x2": 0.442, "x3": 0.0}

# Run with rule="sobol" and rule="latin_hypercube", compare
for rule in ["sobol", "latin_hypercube"]:
    # ... set up MCSampler with rule=rule ...
    # ... run on Ishigami ...
    # ... compare S1 to true_s1 ...
```

If the Sobol-rule indices are far from the true values, the study's indices are
unreliable.

---

## 4. Recommendation

1. **Studies that use `MCSampler` must use `rule="latin_hypercube"` and
   `centred_qmc_analysis()` from `uq/common/sobol.py`.** Studies 2, 4 and 5 were
   switched to Latin hypercube in #1260 (3 and 9 already used it), and all five
   now use the centred estimator.
2. **Studies that use `PCESampler` (1, 6, 7, 8) are not affected**, because their
   Sobol indices come from the polynomial coefficients, not from a Saltelli split.
3. **New studies should default to `rule="latin_hypercube"`** until the EasyVVUQ
   Sobol sequence issue is resolved upstream.
4. **Always include a sampler check** (step 2 of Study 9) that verifies the
   sampler against a known benchmark (Ishigami) before trusting the results.

---

## 5. References

- Study 9: `docs/uq/study9-security-posture.md`
- Study 9 run script: `uq/study9_security_posture/run_security_uq.py`
- EasyVVUQ MCSampler: https://github.com/UCL-CCS/EasyVVUQ
- Saltelli, A. (2002). "Making best use of model evaluations to compute
  sensitivity indices." *Computer Physics Communications*, 145(2), 280-297.
- Ishigami, T. & Homma, T. (1990). "An importance quantification technique in
  uncertainty analysis for computer models." *First International Symposium on
  Uncertainty Modeling and Analysis*.

