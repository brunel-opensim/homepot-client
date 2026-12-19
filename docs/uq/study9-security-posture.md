# Study 9 — Security Posture Sensitivity

**Status:** Implemented and executed (38 400 samples, 15 December 2026). Re-run with
the centred first-order estimator in December 2026 (#1260); total-order indices and
all baseline results are unchanged.  
**Script:** `uq/study9_security_posture/run_security_uq.py`  
**Model:** `uq/study9_security_posture/security_model.py`  
**Code under analysis (imported, not copied):**
`ai/anomaly_detection.py` — `AnomalyDetector.check_anomaly()`;
`ai/anomaly_levels.py` — `classify_anomaly_level()`,
`is_critical_security_finding()`, `SCAN_EXTRA_METRIC_KEYS`.

> For setup instructions and an overview of all studies, see [UQ Overview](overview.md).

---

## Table of Contents

1. [Study purpose](#study-purpose)
2. [What is real code and what is modelled](#what-is-real-code-and-what-is-modelled)
3. [Scenarios and ground truth](#scenarios-and-ground-truth)
4. [Settings varied](#settings-varied)
5. [Quantities of interest](#quantities-of-interest)
6. [Method](#method)
7. [Results](#results)
8. [Key findings](#key-findings)
9. [Limitations](#limitations)
10. [Recommendations](#recommendations)
11. [How to run](#how-to-run)

---

## Study purpose

Study 9 asks: **when a device's security posture goes wrong, does HOMEPOT
raise the right alert level, how fast, and which settings decide it?**

The device posture checks (antivirus, real-time protection, definitions age,
active threats, firewall, OS update age, agent file integrity, disk encryption,
Secure Boot) went live in December 2026. Earlier studies only measured the
anomaly *score*. The live system acts on the *level* (0-3), on persistence
(3 breaches in 60 minutes gives Level 2) and on the forced Level 3 for threats
and integrity mismatch. This study measures those.

The score alone is a poor output for security: with the shipped weights, 691
of 768 combinations of nine security signals hit the 0.8 cap (score is capped
at 1.0, then multiplied by `sensitivity` 0.8).

## What is real code and what is modelled

| Part | Source | How the study uses it |
| --- | --- | --- |
| Score | `AnomalyDetector.check_anomaly()` | Imported; weights, thresholds and `sensitivity` overridden per sample |
| Level 0-3 | `classify_anomaly_level()` | Imported from `ai/anomaly_levels.py` |
| Forced Level 3 | `is_critical_security_finding()` | Imported |
| Keys the live scan scores | `SCAN_EXTRA_METRIC_KEYS` | Imported; the "live" pipeline drops every other key |
| Defaults | `ai/config.yaml`, `agent-config.json` | Read at run time, never typed in |
| Agent security loop | `real_device_agent.security_loop` | Modelled: fast signals every `security_interval_seconds`, slow signals every 4th cycle |
| Telemetry | `telemetry_interval_seconds` = 30 s | Modelled: cached posture reaches the database on the next post |
| Scan | `scan_and_persist`, every 5 min | Modelled: breaches counted in the last 60 min, as in the code |

`classify_anomaly_level` and the key list moved from
`backend/src/homepot/app/ai_ops/anomaly_scan.py` to `ai/anomaly_levels.py` so
the study can import them without a database. `anomaly_scan.py` imports them
from there, so the live scan and the study run the same lines.

Each scenario has a fixed fleet of 200 devices (seed 2026). A device's problem
starts at t = 0 and stays; scan history before t = 0 is clean. Timing offsets
(where the agent loop, telemetry and scan are in their cycles) are drawn once
per device, so every sample sees the same fleet and all output variance comes
from the settings.

Two pipelines are replayed for every device:

- **live**: only the keys in `SCAN_EXTRA_METRIC_KEYS` reach the detector, as in
  production today.
- **full**: every stored posture key reaches the detector.

## Scenarios and ground truth

| Scenario | Devices | Ground truth |
| --- | --- | --- |
| `healthy` | All controls on; definitions age ~ Exponential(mean 1 day); OS update age uniform 0-40 days | controls OK |
| `linux_no_av` | No antivirus installed (`av_status=none`), firewall on, encryption yes or unknown | controls OK |
| `one_control_off` | Healthy plus one of: antivirus off (with real-time off), real-time off only, firewall off, disk encryption off | unsafe, expect Level 2+ |
| `layered` | Healthy plus 2 or 3 of those controls off | unsafe, expect Level 2+ |
| `compromised` | Active threats 1-5 (50%) or agent file-integrity mismatch (50%); 30% also one control off | critical, expect Level 3 |
| `silent` | Every signal unknown (collector failed or not elevated) | unknown |

"Unsafe" is defined by the four binary controls only. Stale definitions or OS
updates alone are not counted as unsafe, because where to draw that line is the
policy question the thresholds answer.

## Settings varied

13 inputs, each `Uniform(low, high)`. Every shipped value lies inside its range
(checked by the run script and by a unit test).

| Setting | Shipped | Range |
| --- | --- | --- |
| `w_av_disabled` | 0.4 | 0.2-0.6 |
| `w_av_none` | 0.2 | 0.0-0.4 |
| `w_real_time_off` | 0.4 | 0.2-0.6 |
| `w_firewall_disabled` | 0.3 | 0.1-0.5 |
| `w_disk_encryption_disabled` | 0.5 | 0.3-0.7 |
| `w_stale_definitions` | 0.3 | 0.1-0.5 |
| `w_stale_os_updates` | 0.2 | 0.0-0.4 |
| `sensitivity` | 0.8 | 0.6-1.0 |
| `critical_score` | 0.8 | 0.6-0.95 |
| `av_definitions_max_age_days` | 30 | 7-60 |
| `os_security_update_max_age_days` | 30 | 14-90 |
| `persistent_breach_count` | 3 | 2-6 (rounded) |
| `security_interval_seconds` | 900 | 300-1800 |

## Quantities of interest

Each is a fleet-level rate or mean, computed for both pipelines.

| QoI | Meaning |
| --- | --- |
| `p_alarm` | Share of devices that end at Level 2 or 3 |
| `p_critical` | Share that end at Level 3 |
| `missed_rate` | Share of unsafe devices below Level 2, plus critical devices below Level 3 |
| `alarm_rate_controls_ok` | Share of devices with every control on that end at Level 2+ |
| `mean_minutes_to_alarm` | Mean minutes from t = 0 to the first Level 2+ scan; a device never alarmed counts as 360 (the replay length) |
| `mean_score` | Mean final score (for comparison with Studies 1-4) |

## Method

- **Sampler:** EasyVVUQ `MCSampler`, Saltelli plan, `rule="latin_hypercube"`,
  N = 512 per matrix, so 512 x (13 + 2) = 7 680 samples per scenario and
  38 400 in total (5 scenarios; `silent` is baseline only).
- **Analysis:** `centred_qmc_analysis()` from `uq/common/sobol.py` (EasyVVUQ's
  `QMCAnalysis` with a shift-invariant first-order estimator), first- and
  total-order Sobol indices with 95% bootstrap intervals, only for QoIs that vary
  in that scenario.
- **Sampler check:** before the campaigns, the same sampler and estimators run on
  the Ishigami function, whose indices are known exactly, and on Ishigami + 100,
  which must give the same indices. Result: S1 = [0.32, 0.44, -0.01] (exact 0.31,
  0.44, 0), ST = [0.55, 0.46, 0.25] (exact 0.56, 0.44, 0.24). The run stops if any
  index is off by more than 0.1, so a bad sampling rule or a first-order estimator
  that is not shift-invariant both fail it.
- **Invariant checks** on every one of the 38 400 samples (all passed):
    1. Every compromised device reaches Level 3.
    2. With every stored key scored, every unsafe device reaches Level 2+.
    3. Scoring more keys never lowers the alarm rate.

### Why not `rule="sobol"`

`MCSampler` draws one sequence of 2N points and splits it into the two Saltelli
matrices. With the Sobol sequence the two halves are strongly correlated
(per-input correlation up to +/-0.99 for this study's N = 256 first run). The
estimator assumes they are independent, so the indices are wrong. On Ishigami,
`rule="sobol"` gives S1(x1) = 0.05-0.09 instead of 0.314 and S1(x3) about 0.2
instead of 0. The first run of this study used it and gave impossible results
(for example ST = 0.02 for `security_interval_seconds` on detection time,
although detection time correlates 0.999 with it).

Studies 2, 4 and 5 used `rule="sobol"` (correlation between the halves up to
+0.79 at their N). They were re-run with `rule="latin_hypercube"` and the centred
estimator in #1260; see [EasyVVUQ Sampling Methods](easyvvuq-sampling-methods.md).

## Results

### Baseline at shipped settings

| Scenario | Level 2+ (live / full) | Level 3 (live / full) | Missed (live / full) | Mean minutes to Level 2+ (live / full) |
| --- | --- | --- | --- | --- |
| `healthy` | 21% / 21% | 0% / 0% | n/a | 294 / 294 (mostly never) |
| `linux_no_av` | 100% / 100% | 0% / 0% | n/a | 19 / 19 |
| `one_control_off` | 82% / 100% | 3% / 3% | 17.5% / 0% | 87 / 32 |
| `layered` | 100% / 100% | 39% / 69.5% | 0% / 0% | 22 / 21 |
| `compromised` | 100% / 100% | 100% / 100% | 0% / 0% | 21 / 21 |
| `silent` | 0% / 0% | 0% / 0% | n/a | never |

Per problem type at shipped settings (live scan):

| Problem | Ends at | Median minutes to Level 2+ | Worst case |
| --- | --- | --- | --- |
| Active threat | Level 3, all devices | 10 | 20 |
| Agent file-integrity mismatch | Level 3, all devices | 32 | 64 |
| Antivirus off | Level 2 (85%) or 3 | 17 | 28 |
| Real-time protection off | Level 2, all | 21 | 29 |
| Firewall off | Level 2, all | 47 | 73 |
| Disk encryption off | **Level 0 for 35 of 54 devices**; the 19 others alarm only because their OS updates are also stale | 36 | 70 |
| No antivirus on Linux | Level 2, all | 19 | 29 |

### Uncertainty and sensitivity over the settings ranges

Total-order Sobol index (95% bootstrap interval) for the inputs that matter;
every other input is below 0.03.

| Scenario / QoI | Mean (P10-P90) | Main drivers (ST) |
| --- | --- | --- |
| `healthy` / alarm rate, controls OK | 0.11 (0.00-0.45) | `os_security_update_max_age_days` 1.03 [0.95, 1.12] |
| `linux_no_av` / minutes to alarm | 25 (15-36) | `persistent_breach_count` 0.86 [0.77, 0.94]; `security_interval_seconds` 0.17 [0.15, 0.19] |
| `one_control_off` / missed rate (live) | 0.23 (0.11-0.27) | `os_security_update_max_age_days` 1.03 [0.94, 1.12] |
| `one_control_off` / minutes to alarm (live) | 111 (74-132) | `os_security_update_max_age_days` 0.86; `security_interval_seconds` 0.08; `persistent_breach_count` 0.06 |
| `layered` / share at Level 3 (live) | 0.26 (0.00-0.73) | `sensitivity` 0.59 [0.50, 0.67]; `critical_score` 0.49 [0.41, 0.57]; `w_real_time_off` 0.18; `w_av_disabled` 0.11 |
| `layered` / minutes to alarm (live) | 27 (16-40) | `persistent_breach_count` 0.48 [0.42, 0.53]; `security_interval_seconds` 0.35 [0.31, 0.38] |
| `compromised` / minutes to alarm | 24 (12-36) | `security_interval_seconds` 1.08 [1.00, 1.17] |

Indices slightly above 1 (1.03, 1.08) are sampling noise: their 95% intervals
include 1, and each of those QoIs depends on one input only.

In `one_control_off` the missed rate with every key scored is 0 for every
sample, and in `linux_no_av` the alarm rate is 1.0 for every sample, so no
setting in the ranges changes them.

The figure `uq/study9_security_posture/figs/sobol_total_security.png` shows the
full total-order table.

## Key findings

1. **The live scan misses disk encryption.** Disk encryption, Secure Boot,
   pending reboot, pending updates, service stopped, clock skew, network
   quality, SMART disk and thermal throttling are stored in `extra_metrics` but
   are not in `SCAN_EXTRA_METRIC_KEYS`, so the scheduled scan never scores them.
   In `one_control_off`, 17.5% of unsafe devices (65% of the encryption-off
   devices) stay at Level 0. No weight or threshold in the ranges fixes this:
   the missed rate depends only on whether OS updates are also stale.
2. **Every Linux device without antivirus is permanently Level 2.** The
   `av_none` weight is above 0 in the whole range, so each scan is a breach and
   persistence promotes it within 10-41 minutes. Across all settings the alarm
   rate on these devices is 100%.
3. **The OS-update threshold alone decides alarms on healthy devices.** On
   healthy devices the alarm rate runs from 0% to 66% and
   `os_security_update_max_age_days` explains all of it. At the shipped 30 days,
   21% of healthy devices with a 0-40 day patch age end at Level 2. This number
   depends on the assumed patch-age spread; the real spread should come from
   `device_posture_events`.
4. **Forced Level 3 is robust.** Threats and integrity mismatch reach Level 3 for
   every setting tried. Their detection time depends only on
   `security_interval_seconds`: 10 minutes median for a threat, but 32 minutes
   median and up to 64 minutes for an integrity mismatch, because file integrity
   is a slow signal checked every 4th cycle.
5. **Whether several failures together reach Level 3 depends on `sensitivity`
   and `critical_score` together.** For layered failures the share at Level 3
   runs from 0% to 90%, and total-order indices (0.59 and 0.49) are far above
   first-order (0.24 and 0.27): the two settings interact. Tune them together.
6. **Detection time for ordinary failures is set by `persistent_breach_count`
   and the security interval,** not by weights. Firewall off takes 47 minutes
   median and up to 73 minutes at shipped settings.
7. **A device that reports nothing looks safe.** All-unknown posture scores 0
   and stays at Level 0.

## Limitations

- Fleets are synthetic. The device-state shares and patch-age spread are
  assumptions; findings 1, 2, 4, 5, 6 and 7 are structural and do not depend on
  them, finding 3 does.
- The scan loop is replayed, not run against a database. It follows
  `scan_and_persist` line by line for the level and breach window, but database
  timing, missed scans and agent restarts are not modelled.
- Non-security metrics are held healthy, so breaches from CPU, errors or
  connectivity never mix with security breaches.
- The agent file-integrity baseline is trust-on-first-use; a device tampered
  before its first report would never show a mismatch. Not modelled.
- Gates A-E and autonomy do not read the anomaly level today, so the study does
  not measure trust mode or auto-actions.

## Recommendations

1. Decide which stored posture keys the live scan should score, then add them to
   `SCAN_EXTRA_METRIC_KEYS`. Check `pending_update_count` first: its threshold
   is 0, so adding it would put almost every Windows device at Level 2.
2. Decide how to treat "no antivirus installed" on Linux: a weight of 0, a
   per-OS rule, or keep it and accept a permanent warning.
3. Fit the OS-update age spread from `device_posture_events` and re-run to set
   `os_security_update_max_age_days`.
4. Consider checking agent file integrity every cycle (it is a local hash), so a
   mismatch is found in about 10 minutes instead of up to 64.
5. Treat an all-unknown posture as a finding of its own.
6. Re-run Studies 2, 4 and 5 with `rule="latin_hypercube"`.

## How to run

On the server (EasyVVUQ venv), about 30-90 minutes:

```bash
cd /var/www/homepot.cabera.com
HOMEPOT_PATH=$(pwd) MPLBACKEND=Agg \
  /home/demouser/easyvvuq/.venv/bin/python \
  uq/study9_security_posture/run_security_uq.py
```

Baseline table only, no EasyVVUQ needed (a few seconds):

```bash
python uq/study9_security_posture/security_model.py
```

Outputs (gitignored): `results_baseline.json`, `results_<scenario>.json`,
`results_summary.json` and `figs/sobol_total_security.png` in the study
folder. `STUDY9_N_MC` (default 512) and `STUDY9_WORKERS` (default 4) control
the size and parallelism.
