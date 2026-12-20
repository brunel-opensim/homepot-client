# Study 3 — Push Notification Delivery Reliability UQ

**Status:** Implemented and executed.  
**Script:** `uq/study3_push/run_push_uq.py`  
**Model runner:** `uq/study3_push/push_runner.py`  
**Model under analysis:** Push notification delivery (probabilistic model)

> For setup instructions and an overview of all studies, see [UQ Overview](overview.md).

---

## Table of Contents

1. [Study purpose](#study-purpose)
2. [Background and motivation](#background-and-motivation)
3. [Methodology](#methodology)
4. [Results](#results)
5. [Key findings](#key-findings)
6. [Recommendations](#recommendations)
7. [Limitations and next improvements](#limitations-and-next-improvements)

---

## Study purpose

### Problem statement

The current `SimulationProvider` assumes a fixed `success_rate=0.95`. In production,
delivery reliability and completion time vary across campaigns, but this uncertainty
is not currently quantified.

This study quantifies uncertainty for campaign outcomes, so product and engineering
teams can answer questions like:

- "If we notify 50 devices, what is the probability at least 45 receive it?"
- "How many failures should we expect on average, and in worse-decile cases?"
- "Which uncertainty matters most: per-device success probability, fleet size, or
  network conditions (Wi-Fi, latency)?"

### Primary outputs evaluated

- `expected_failures`: expected number of failed deliveries in a campaign
- `failure_rate`: expected per-device failure fraction
- `campaign_time_ms`: expected campaign completion time (max of concurrent delays)

---

## Background and motivation

Each device's delivery outcome is a Bernoulli trial: success with probability $p$,
failure with probability $1-p$. With $n$ devices in a campaign and independent
deliveries:

$$\text{failures} \mid n, p \sim \text{Binomial}(n, 1-p)$$

The uncertain inputs are:

| Input | Distribution | Parameters | Mean | Notes |
|---|---|---|---|---|
| `success_rate` $p$ | Beta | $\alpha=19, \beta=1$ | 0.95 | Encodes "≈19 successes per 1 failure" — weakly informative prior |
| `num_devices` $n$ | DiscreteUniform | 1 – 50 | 25.5 | Full range of realistic campaign sizes |
| `delivery_delay_ms` $d$ | Uniform | 100 – 500 ms | 300 | Per-device delivery delay (scales campaign completion time) |
| `network_latency_ms` $l$ | Uniform | 10 – 200 ms | 105 | Network round-trip latency (degrades success rate) |
| `wifi_signal_dbm` $s$ | Uniform | -90 – -40 dBm | -65 | Wi-Fi signal strength (more negative = weaker; degrades success rate) |

Network quality degrades the effective success rate:

$$\text{latency penalty} = \min(l / 500,\; 0.3) \quad \text{(up to 30\% from high latency)}$$

$$\text{signal penalty} = \max(0,\; \min((-s - 70) / 30,\; 0.3)) \quad \text{(up to 30\% from weak signal)}$$

$$p_{\text{eff}} = \max(0.1,\; p - \text{latency penalty} - \text{signal penalty})$$

Campaign completion time is the maximum delay across all $n$ concurrent deliveries:

$$\tau_{\text{campaign}} = \max(\tau_1, \ldots, \tau_n), \quad \tau_i \sim \text{Uniform}(100, 500\text{ ms})$$

$$\mathbb{E}[\tau_{\text{campaign}}] = 100 + d \cdot \frac{n}{n+1} \text{ ms}$$

### Deterministic expected-value runner

`push_runner.py` implements a **deterministic expected-value model** so that the Sobol
variance decomposition is well-defined and numerically stable:

| Output | Formula |
|---|---|
| `expected_failures` | $n(1 - p_{\text{eff}})$ |
| `failure_rate` | $1 - p_{\text{eff}}$ |
| `campaign_time_ms` | $100 + d \cdot \tfrac{n}{n+1}$ |

Post-collation $P(\text{at least }k\text{ succeed})$ is computed from
`scipy.stats.binom.cdf` applied to the mean success rate from the collated samples.

### Scope assumptions

- Independent device deliveries
- Per-device delivery delay in [100, 500] ms (sampled per campaign)
- Network quality (latency, Wi-Fi signal) modulates the effective per-device success rate
- Campaign-level QoIs are expected values, not single stochastic realizations

These assumptions are reasonable for first-order UQ, but they likely under-represent
correlation effects (for example regional outages or gateway throttling).

---

## Methodology

Study 3 uses the same **EasyVVUQ `MCSampler` + `QMCAnalysis`** framework as Study 2.

### Sampling plan

- **d = 5** inputs, **N_MC = 5,000** (default) → **35,000 Saltelli samples** (main campaign;
  `STUDY3_N_MC` override)
- Three sensitivity campaigns at N_MC = 1,000 (2 inputs → 4,000 samples each, 12,000
  in total) with alternative Beta priors on `success_rate` (network params held at
  nominal)
- The results below are from the default run (an earlier run used
  `STUDY3_N_MC=10000`; the indices agree)
- Executed with `ThreadPoolExecutor(max_workers=4)`

### Why this method

- Saltelli/QMC provides robust estimates of moments and Sobol sensitivity indices
- The deterministic runner isolates input uncertainty from Monte Carlo noise in the model evaluations
- Separate prior-sensitivity campaigns make assumption risk explicit

**Note on scipy compatibility:** chaospy 4.3.2 calls `scipy.special.btdtri` which
was removed in scipy ≥ 1.14. A one-line alias (`btdtri = betaincinv`) is applied
before chaospy is imported. This will be removable once chaospy is updated.

### How the pipeline works end-to-end

```
EasyVVUQ campaign  (run_push_uq.py)
│
├─ MCSampler (Saltelli) → 35 000 input combinations (N_MC = 5,000, d = 5)
│
├─ GenericEncoder        → writes each set of values into input.json
│                           (template: push_runner.template)
│
├─ ExecuteLocal          → for each sample, runs:
│                              push_runner.py
│                                  reads input.json
│                                  computes expected_failures, failure_rate,
│                                  campaign_time_ms analytically
│                                  writes output.json
│
├─ JSONDecoder           → collects results into campaign database
│
└─ QMCAnalysis           → computes:
                               - mean, std, percentiles of all three QoIs
                               - first-order Sobol indices for all 5 inputs
```

### Run

```bash
# From the homepot-client root:
HOMEPOT_PATH=$(pwd) .venv/bin/python uq/study3_push/run_push_uq.py
```

---

## Results

Re-run in December 2026 (#1260) at the script default **N_MC = 5,000: 35,000
Saltelli samples (5 inputs)**, with `rule="latin_hypercube"` and the centred
first-order estimator from `uq/common/sobol.py` (see
[EasyVVUQ Sampling Methods](easyvvuq-sampling-methods.md)). The main-campaign
indices agree with the earlier N_MC = 10,000 run to within 0.04, except
`campaign_time_ms` / delivery delay (0.99 then, 0.90 now; it remains the only
driver); the
prior-sensitivity indices, whose output has a small spread around its mean, moved
from 1.07–1.24 to 0.98–1.02, within sampling error of their exact value of 1.

### Main campaign (5 inputs: p, n, delivery delay, latency, Wi-Fi)

| QoI | Mean | Std | P10 | P90 | Unit |
|---|---|---|---|---|---|
| `expected_failures` | **8.73** | 6.91 | 1.30 | 18.39 | devices |
| `failure_rate` | **33.9%** | 16.6% | 12.5% | 59.7% | fraction |
| `campaign_time_ms` | **379.5** | 111.8 | 227.5 | 536.3 | ms |

![Distribution of failure rate (5 inputs, N_MC=5,000)](images/failure_rate_hist.png)

### First-order Sobol indices (main campaign, 5 inputs)

| QoI | success_rate | num_devices | delivery_delay | latency | Wi-Fi | Interpretation |
|---|---|---|---|---|---|---|
| `expected_failures` | 0.03 | **0.49** | ~0 | 0.13 | 0.24 | Fleet size dominates, then Wi-Fi, then latency |
| `failure_rate` | 0.08 | ~0 | ~0 | **0.32** | **0.62** | Wi-Fi signal dominates; latency second |
| `campaign_time_ms` | ~0 | 0.05 | **0.90** | ~0 | ~0 | Delivery delay dominates (saturation model) |

### Sensitivity to `success_rate` assumption

Three additional campaigns (N_MC = 1,000 each) hold the network params at their
nominal defaults and vary only `success_rate` + `num_devices`:

| Prior | E[fail rate] | S₁(success_rate) | Notes |
|---|---|---|---|
| Optimistic Beta(95, 5) | 15.0% | 0.98 | mean 0.95, tight spread |
| Nominal Beta(19, 1) | 15.0% | 1.02 | nominal |
| Pessimistic Beta(9, 1) | 20.0% | 1.01 | mean 0.90 |

With the network params fixed, the latency penalty is a constant offset (0.1), so
`failure_rate = 1.1 − p` and `success_rate` regains full control (S₁ ≈ 1). In the
main campaign the network penalties *vary* and become the dominant drivers — this is
the reason for the shift from `success_rate` (old model) to `wifi_signal_dbm`.

![Sensitivity to success_rate assumption — three Beta priors compared](images/failure_sensitivity.png)

> **Note:** the P(≥k succeed) table and fleet-size plots from the earlier model are
> omitted here — the network-penalty model changes the effective success rate enough
> that those derived values must be regenerated from the current collated samples.

---

## Key findings

### Reliability interpretation

- Under the nominal prior, expected failures average **8.73 devices per campaign**,
  with broad uncertainty (P90 = **18.39** expected failures).
- The mean failure rate is **33.9%** — far higher than the ~5% implied by the
  success-rate prior alone, because weak Wi-Fi and high latency degrade the effective
  success rate.

### Sensitivity interpretation

- `failure_rate` is driven primarily by **Wi-Fi signal strength** (S₁ = 0.62) and
  **network latency** (S₁ = 0.32), not by the `success_rate` prior (S₁ = 0.08).
- `expected_failures` is driven by **fleet size** (S₁ = 0.49), then Wi-Fi (0.24) and latency (0.13).
- `campaign_time_ms` is almost entirely **delivery delay** (S₁ = 0.90).
- Holding the network params fixed restores `success_rate` as the dominant
  `failure_rate` driver (S₁ = 0.98–1.02, exact value 1), confirming the network penalties are the
  reason for the shift.

### Decision interpretation

- Network conditions (Wi-Fi, latency) are the first-order driver of push reliability,
  more so than the per-device success-rate prior.
- Mean failure rate (34%) hides a wide tail (P90 ≈ 60%); use distribution-based SLOs
  rather than the mean alone.

---

## Recommendations

1. Use confidence-based SLOs for campaign reliability, not only mean failure rate.
2. Track and update empirical posteriors for `success_rate` *and* the network-condition
   distributions (Wi-Fi, latency) from production logs; rerun this study periodically.
3. Report two reliability views in product dashboards:
   - $P(\ge k\text{ successes} \mid n)$ for key thresholds
   - Worst-decile (P90/P95) expected failures
4. For large campaigns, design fallback behaviour explicitly for non-negligible shortfall
   probabilities (for example retries, delayed second wave, or channel failover).
5. Keep the deterministic UQ runner for sensitivity attribution, and complement it with
   scenario tests that include correlated failures.

---

## Limitations and next improvements

- Independence assumption may be optimistic; real outages are often correlated.
- Delay model is simple and may miss queueing/network saturation effects.
- The current $P(\ge k)$ summary uses a mean success rate from collated samples;
  a full posterior predictive treatment could better represent epistemic uncertainty.

Suggested next iteration:

1. Add a correlated-failure latent variable (for example campaign-level outage factor).
2. Compare independent vs correlated models on the same historical campaigns.
3. Add P95/P99 tail metrics and explicit risk thresholds to acceptance criteria.
