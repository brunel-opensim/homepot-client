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

## 3. Impact on existing studies

Studies 2, 4, and 5 currently use `rule="sobol"` and may have **incorrect
Sobol indices**. Their findings and recommendations should be re-verified.

| Study | Current rule | Status | Action needed |
|---|---|---|---|
| Study 1 (Anomaly) | Sobol | ✅ Verified — uses PCE, not Saltelli Sobol | None |
| Study 2 (Simulator) | Sobol | ⚠️ May be affected | Re-run with Latin hypercube |
| Study 3 (Push) | Sobol | ⚠️ May be affected | Re-run with Latin hypercube |
| Study 4 (Extended) | Sobol | ⚠️ May be affected | Re-run with Latin hypercube |
| Study 5 (Gates) | Sobol | ⚠️ May be affected | Re-run with Latin hypercube |
| Study 6 (Failure Predictor) | Sobol | ⚠️ May be affected | Re-run with Latin hypercube |
| Study 7 (Context Budget) | Sobol | ⚠️ May be affected | Re-run with Latin hypercube |
| Study 8 (Real LLM) | Sobol | ⚠️ May be affected | Re-run with Latin hypercube |
| Study 9 (Security Posture) | Latin hypercube | ✅ Correct | None |

**Note**: Studies that use PCE (Polynomial Chaos Expansion) analysis rather than
Sobol indices may be less affected, since PCE doesn't rely on the Saltelli
estimator. However, the Sobol indices extracted from PCE results would still
be affected.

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

1. **All studies using Sobol indices should be re-run with `rule="latin_hypercube"`**
   and their published indices updated.
2. **Studies that only report PCE coefficients (not Sobol indices) are likely
   unaffected**, but the Sobol indices extracted from PCE should be re-checked.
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
PYEOF
echo "written"