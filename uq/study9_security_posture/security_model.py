"""Study 9 model: from a device's security posture to the live alert level.

This module has no EasyVVUQ dependency. It is imported by ``security_runner.py``
(one EasyVVUQ sample) and by ``run_security_uq.py`` (baseline table), and it can
be run on its own to print the baseline at the current ``ai/config.yaml``::

    python uq/study9_security_posture/security_model.py

What is real HOMEPOT code and what is modelled
----------------------------------------------
Real code (imported, never copied):

* ``ai.anomaly_detection.AnomalyDetector.check_anomaly`` - the score.
* ``ai.anomaly_levels.classify_anomaly_level`` - the 0-3 level rule.
* ``ai.anomaly_levels.is_critical_security_finding`` - forced Level 3.
* ``ai.anomaly_levels.SCAN_EXTRA_METRIC_KEYS`` - the keys the live scan scores.
* Defaults for every setting come from ``ai/config.yaml`` and
  ``backend/src/homepot/agent/agent-config.json``.

Modelled here (the scan loop needs a database, so its timing is replayed):

* The agent's security loop: fast signals every ``security_interval_seconds``,
  slow signals every ``security_slow_every_cycles`` cycles
  (``real_device_agent.security_loop``).
* Telemetry carries the cached posture every ``telemetry_interval_seconds``.
* The backend scan runs every ``scan_interval_minutes`` and counts breaches
  (score > 0) in the last ``persistence_window_minutes``
  (``anomaly_scan.scan_and_persist``).

Each device's problem starts at t = 0 and stays. Scan history before t = 0 is
clean. Timing offsets are drawn once per device with a fixed seed and scaled by
the sampled intervals, so every EasyVVUQ sample sees the same fleet (common
random numbers) and all output variance comes from the settings.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import math
import os
from pathlib import Path
import random
import sys
from typing import Any, Dict, List, Optional, Tuple

_HOMEPOT_PATH = os.environ.get(
    "HOMEPOT_PATH",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")),
)
if _HOMEPOT_PATH not in sys.path:
    sys.path.insert(0, _HOMEPOT_PATH)

from ai.anomaly_detection import AnomalyDetector  # noqa: E402
from ai.anomaly_levels import (  # noqa: E402
    DEFAULT_PERSISTENT_BREACH_COUNT,
    SCAN_EXTRA_METRIC_KEYS,
    classify_anomaly_level,
    is_critical_security_finding,
)
from ai.config import load_ai_config  # noqa: E402

logging.getLogger("ai").setLevel(logging.WARNING)

# ---------------------------------------------------------------------------
# Fixed study constants
# ---------------------------------------------------------------------------
#: Devices per scenario fleet. Fixed so every sample sees the same fleet.
N_DEVICES = 200
#: Seed for the fleet and timing offsets.
FLEET_SEED = 2026
#: Replay length. Long enough for a slow check at 1800 s x 4 cycles plus
#: a full persistence window.
HORIZON_MINUTES = 360

#: Signals the agent collects on every security cycle
#: (``security_checks.collect_security_posture``, fast path).
FAST_SIGNALS = (
    "av_status",
    "av_real_time_protection",
    "av_definitions_age_days",
    "active_threat_count",
)
#: Signals collected only when ``include_slow`` is true.
SLOW_SIGNALS = (
    "firewall_status",
    "os_security_update_age_days",
    "agent_file_integrity",
    "disk_encryption_status",
    "secure_boot_status",
)
POSTURE_SIGNALS = FAST_SIGNALS + SLOW_SIGNALS

#: Non-security metrics of a healthy device. They score 0 at the shipped
#: thresholds, so every breach in this study comes from security posture.
HEALTHY_BASE_METRICS: Dict[str, Any] = {
    "cpu_percent": 20.0,
    "memory_percent": 40.0,
    "disk_percent": 50.0,
    "error_rate": 0.0,
    "network_latency_ms": 50.0,
    "flapping_count": 0.0,
    "consecutive_failures": 0.0,
    "connectivity_offline": False,
    "no_telemetry": False,
    "stale_telemetry": False,
}

#: Posture of a fully healthy Windows device (all controls on).
CLEAN_POSTURE: Dict[str, Any] = {
    "av_status": "yes",
    "av_real_time_protection": "yes",
    "av_definitions_age_days": 0,
    "active_threat_count": 0,
    "firewall_status": "yes",
    "os_security_update_age_days": 0,
    "agent_file_integrity": "match",
    "disk_encryption_status": "yes",
    "secure_boot_status": "yes",
}

#: Controls whose failure makes a device unsafe (ground truth, see docs).
CONTROL_FAILURES: Dict[str, Dict[str, Any]] = {
    # Windows reports AntivirusEnabled=False together with real-time off.
    "av_off": {"av_status": "no", "av_real_time_protection": "no"},
    "real_time_off": {"av_real_time_protection": "no"},
    "firewall_off": {"firewall_status": "no"},
    "encryption_off": {"disk_encryption_status": "no"},
}

SCENARIOS = (
    "healthy",
    "linux_no_av",
    "one_control_off",
    "layered",
    "compromised",
    "silent",
)

# ---------------------------------------------------------------------------
# Settings (EasyVVUQ inputs)
# ---------------------------------------------------------------------------
#: Study parameter -> ``anomaly_detection.score_weights`` key.
WEIGHT_PARAMS: Dict[str, str] = {
    "w_av_disabled": "av_disabled",
    "w_av_none": "av_none",
    "w_real_time_off": "real_time_protection_off",
    "w_firewall_disabled": "firewall_disabled",
    "w_disk_encryption_disabled": "disk_encryption_disabled",
    "w_stale_definitions": "stale_definitions",
    "w_stale_os_updates": "stale_os_updates",
}
#: Study parameter -> ``anomaly_detection.thresholds`` key.
THRESHOLD_PARAMS: Dict[str, str] = {
    "av_definitions_max_age_days": "av_definitions_max_age_days",
    "os_security_update_max_age_days": "os_security_update_max_age_days",
}

#: Uniform ranges sampled by EasyVVUQ. Each range contains the shipped
#: default (checked by ``backend/tests/test_uq_study9_security_model.py``).
PARAM_RANGES: Dict[str, Tuple[float, float]] = {
    "w_av_disabled": (0.2, 0.6),
    "w_av_none": (0.0, 0.4),
    "w_real_time_off": (0.2, 0.6),
    "w_firewall_disabled": (0.1, 0.5),
    "w_disk_encryption_disabled": (0.3, 0.7),
    "w_stale_definitions": (0.1, 0.5),
    "w_stale_os_updates": (0.0, 0.4),
    "sensitivity": (0.6, 1.0),
    "critical_score": (0.6, 0.95),
    "av_definitions_max_age_days": (7.0, 60.0),
    "os_security_update_max_age_days": (14.0, 90.0),
    # Rounded to an integer 2..6 in ``Settings.from_dict``.
    "persistent_breach_count": (1.5, 6.5),
    "security_interval_seconds": (300.0, 1800.0),
}
PARAM_ORDER = list(PARAM_RANGES)

_AGENT_CONFIG = Path(_HOMEPOT_PATH) / "backend/src/homepot/agent/agent-config.json"


def _agent_config() -> Dict[str, Any]:
    try:
        with open(_AGENT_CONFIG) as fh:
            data: Dict[str, Any] = json.load(fh)
            return data
    except (OSError, ValueError):
        return {}


@dataclass(frozen=True)
class Timing:
    """Cadences that are read from config and not varied by the study."""

    telemetry_interval_seconds: float
    security_slow_every_cycles: int
    scan_interval_seconds: float
    persistence_window_seconds: float

    @classmethod
    def from_config(cls) -> "Timing":
        """Read the shipped cadences (agent-config.json and ai/config.yaml)."""
        agent = _agent_config()
        section = load_ai_config().get("anomaly_detection", {}) or {}
        return cls(
            telemetry_interval_seconds=float(
                agent.get("telemetry_interval_seconds", 30)
            ),
            security_slow_every_cycles=max(
                1, int(agent.get("security_slow_every_cycles", 4))
            ),
            scan_interval_seconds=60.0 * float(section.get("scan_interval_minutes", 5)),
            persistence_window_seconds=60.0
            * float(section.get("persistence_window_minutes", 60)),
        )


@dataclass(frozen=True)
class Settings:
    """One point in the settings space (one EasyVVUQ sample)."""

    weights: Dict[str, float]
    thresholds: Dict[str, float]
    sensitivity: float
    critical_score: float
    persistent_breach_count: int
    security_interval_seconds: float

    @classmethod
    def from_dict(cls, values: Dict[str, Any]) -> "Settings":
        """Build settings from a flat dict of study parameters."""
        return cls(
            weights={
                cfg_key: float(values[param])
                for param, cfg_key in WEIGHT_PARAMS.items()
            },
            thresholds={
                cfg_key: float(values[param])
                for param, cfg_key in THRESHOLD_PARAMS.items()
            },
            sensitivity=float(values["sensitivity"]),
            critical_score=float(values["critical_score"]),
            persistent_breach_count=int(
                round(float(values["persistent_breach_count"]))
            ),
            security_interval_seconds=max(
                60.0, float(values["security_interval_seconds"])
            ),
        )


def default_parameters() -> Dict[str, float]:
    """Return the study parameters at their shipped values.

    Read from ``ai/config.yaml`` (through ``AnomalyDetector`` so the code
    fallbacks apply exactly as in production) and ``agent-config.json``.
    """
    detector = AnomalyDetector()
    section = load_ai_config().get("anomaly_detection", {}) or {}
    params: Dict[str, float] = {}
    for param, cfg_key in WEIGHT_PARAMS.items():
        params[param] = float(detector.score_weights[cfg_key])
    for param, cfg_key in THRESHOLD_PARAMS.items():
        params[param] = float(detector.thresholds[cfg_key])
    params["sensitivity"] = float(detector.sensitivity)
    params["critical_score"] = float(detector.levels["critical_score"])
    params["persistent_breach_count"] = float(
        section.get("persistent_breach_count", DEFAULT_PERSISTENT_BREACH_COUNT)
    )
    params["security_interval_seconds"] = float(
        _agent_config().get("security_interval_seconds", 900)
    )
    return params


# ---------------------------------------------------------------------------
# Fleets (device states per scenario)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Device:
    """One device: its posture from t = 0, ground truth and timing offsets."""

    posture: Dict[str, Any]
    truth: str  # "critical" | "unsafe" | "controls_ok" | "unknown"
    cycle_phase: float  # fraction of the security interval, [0, 1)
    slow_phase: float  # where the loop is in its slow cycle at t = 0, [0, 1)
    telemetry_phase: float  # fraction of the telemetry interval, [0, 1)
    scan_phase: float  # fraction of the scan interval, [0, 1)


def _truth(posture: Dict[str, Any]) -> str:
    if is_critical_security_finding(posture):
        return "critical"
    failed = (
        posture.get("av_status") == "no"
        or posture.get("av_real_time_protection") == "no"
        or posture.get("firewall_status") == "no"
        or posture.get("disk_encryption_status") == "no"
    )
    return "unsafe" if failed else "controls_ok"


def _healthy_posture(rng: random.Random) -> Dict[str, Any]:
    posture = dict(CLEAN_POSTURE)
    # Defender definitions update several times a day; a few devices lag.
    posture["av_definitions_age_days"] = int(rng.expovariate(1.0))
    # Monthly patch cycle: 0-40 days since the last security update.
    posture["os_security_update_age_days"] = rng.randint(0, 40)
    return posture


def _scenario_posture(scenario: str, rng: random.Random) -> Dict[str, Any]:
    posture = _healthy_posture(rng)
    controls = list(CONTROL_FAILURES)
    if scenario == "healthy":
        pass
    elif scenario == "linux_no_av":
        posture.update(
            {
                "av_status": "none",
                "av_real_time_protection": "unknown",
                "av_definitions_age_days": None,
                "disk_encryption_status": rng.choice(["yes", "unknown"]),
                "secure_boot_status": "unknown",
            }
        )
    elif scenario == "one_control_off":
        posture.update(CONTROL_FAILURES[rng.choice(controls)])
    elif scenario == "layered":
        for name in rng.sample(controls, rng.choice([2, 3])):
            posture.update(CONTROL_FAILURES[name])
    elif scenario == "compromised":
        if rng.random() < 0.5:
            posture["active_threat_count"] = rng.randint(1, 5)
        else:
            posture["agent_file_integrity"] = "mismatch"
        if rng.random() < 0.3:
            posture.update(CONTROL_FAILURES[rng.choice(controls)])
    elif scenario == "silent":
        posture = {
            "av_status": "unknown",
            "av_real_time_protection": "unknown",
            "av_definitions_age_days": None,
            "active_threat_count": None,
            "firewall_status": "unknown",
            "os_security_update_age_days": None,
            "agent_file_integrity": "unknown",
            "disk_encryption_status": "unknown",
            "secure_boot_status": "unknown",
        }
    else:
        raise ValueError(f"unknown scenario {scenario!r}")
    return posture


def build_fleet(
    scenario: str, n_devices: int = N_DEVICES, seed: int = FLEET_SEED
) -> List[Device]:
    """Return the fixed fleet for a scenario (same seed -> same fleet)."""
    # One RNG per scenario so adding a scenario never changes another fleet.
    rng = random.Random(f"{seed}:{scenario}")
    fleet = []
    for _ in range(n_devices):
        posture = _scenario_posture(scenario, rng)
        truth = "unknown" if scenario == "silent" else _truth(posture)
        fleet.append(
            Device(
                posture=posture,
                truth=truth,
                cycle_phase=rng.random(),
                slow_phase=rng.random(),
                telemetry_phase=rng.random(),
                scan_phase=rng.random(),
            )
        )
    return fleet


# ---------------------------------------------------------------------------
# Replay of agent -> telemetry -> scan for one device
# ---------------------------------------------------------------------------
def _next_tick(t: float, period: float, phase: float) -> float:
    """First tick at or after ``t`` of a clock ticking at ``phase*period + k*period``."""
    first = phase * period
    if t <= first:
        return first
    return first + math.ceil((t - first) / period) * period


def _visible_times(
    device: Device, settings: Settings, timing: Timing
) -> Tuple[float, float]:
    """Return when the backend first sees the fast and the slow signals.

    The security loop runs cycle ``c`` at ``phase*I + c*I``; slow signals are
    collected when ``(offset + c) % slow_every == 0``, where ``offset`` is the
    loop's cycle count at t = 0. The cached value reaches the database with the
    next telemetry post.
    """
    interval = settings.security_interval_seconds
    slow_every = timing.security_slow_every_cycles
    fast_collect = device.cycle_phase * interval  # cycle c = 0
    offset = int(device.slow_phase * slow_every)
    c_slow = (-offset) % slow_every
    slow_collect = fast_collect + c_slow * interval
    tel = timing.telemetry_interval_seconds
    fast_seen = _next_tick(fast_collect, tel, device.telemetry_phase)
    slow_seen = _next_tick(slow_collect, tel, device.telemetry_phase)
    return fast_seen, slow_seen


def _metrics_for(
    posture: Dict[str, Any], visible: Tuple[str, ...], live_scan: bool
) -> Dict[str, Any]:
    """Metrics dict the scan would hand to the detector."""
    metrics = dict(HEALTHY_BASE_METRICS)
    for key in POSTURE_SIGNALS:
        value = posture[key] if key in visible else CLEAN_POSTURE[key]
        if live_scan and key not in SCAN_EXTRA_METRIC_KEYS:
            continue  # stored in extra_metrics, but the live scan drops it
        if value is not None:
            metrics[key] = value
    return metrics


@dataclass(frozen=True)
class DeviceResult:
    """Outcome of one device's replay."""

    final_level: int
    final_score: float
    minutes_to_level2: Optional[float]
    minutes_to_level3: Optional[float]


def replay_device(
    device: Device,
    detector: AnomalyDetector,
    settings: Settings,
    timing: Timing,
    live_scan: bool,
) -> DeviceResult:
    """Replay the scans for one device and return its level history summary."""
    fast_seen, slow_seen = _visible_times(device, settings, timing)
    scored: Dict[Tuple[str, ...], Tuple[float, bool]] = {}
    for visible in ((), FAST_SIGNALS, SLOW_SIGNALS, POSTURE_SIGNALS):
        metrics = _metrics_for(device.posture, visible, live_scan)
        score, _ = detector.check_anomaly(metrics)
        scored[visible] = (score, is_critical_security_finding(metrics))

    scan_period = timing.scan_interval_seconds
    window = timing.persistence_window_seconds
    horizon = HORIZON_MINUTES * 60.0
    breaches: List[float] = []  # scan times with score > 0
    t = device.scan_phase * scan_period
    level = 0
    score = 0.0
    t2: Optional[float] = None
    t3: Optional[float] = None
    while t <= horizon:
        fast = t >= fast_seen
        slow = t >= slow_seen
        visible = (
            POSTURE_SIGNALS
            if fast and slow
            else FAST_SIGNALS if fast else SLOW_SIGNALS if slow else ()
        )
        score, critical = scored[visible]
        # scan_and_persist: prior scans with timestamp >= now - window, plus
        # this scan if it breaches.
        breaches = [b for b in breaches if b >= t - window]
        breach_count = len(breaches) + (1 if score > 0 else 0)
        level = classify_anomaly_level(
            score,
            breach_count=breach_count,
            persistent_breach_count=settings.persistent_breach_count,
            critical_security_finding=critical,
            critical_score=settings.critical_score,
        )
        if score > 0:
            breaches.append(t)
        if level >= 2 and t2 is None:
            t2 = t
        if level >= 3 and t3 is None:
            t3 = t
        t += scan_period
    return DeviceResult(
        final_level=level,
        final_score=score,
        minutes_to_level2=None if t2 is None else t2 / 60.0,
        minutes_to_level3=None if t3 is None else t3 / 60.0,
    )


# ---------------------------------------------------------------------------
# Fleet-level quantities of interest
# ---------------------------------------------------------------------------
QOI_BASE = (
    "p_alarm",
    "p_critical",
    "missed_rate",
    "alarm_rate_controls_ok",
    "mean_minutes_to_alarm",
    "mean_score",
)
PIPELINES = ("live", "full")
QOI_COLUMNS = [f"{q}_{p}" for p in PIPELINES for q in QOI_BASE]


def make_detector(settings: Settings) -> AnomalyDetector:
    """Real detector from ``ai/config.yaml`` with the sampled settings applied."""
    detector = AnomalyDetector(sensitivity=settings.sensitivity)
    detector.score_weights.update(settings.weights)
    detector.thresholds.update(settings.thresholds)
    return detector


def evaluate(
    scenario: str,
    params: Dict[str, Any],
    fleet: Optional[List[Device]] = None,
    timing: Optional[Timing] = None,
) -> Dict[str, float]:
    """Run one settings sample over a scenario fleet; return all QoIs.

    ``missed_rate``: share of critical/unsafe devices whose final level is
    below the expected one (3 for critical, 2 for unsafe); 0 when the fleet
    has none. ``alarm_rate_controls_ok``: share of devices with every control
    on that end at Level 2 or 3; 0 when the fleet has none.
    ``mean_minutes_to_alarm``: mean minutes from t = 0 to the first Level 2+
    scan, counting devices never alarmed as ``HORIZON_MINUTES`` (censored).
    """
    settings = Settings.from_dict(params)
    timing = timing or Timing.from_config()
    fleet = fleet if fleet is not None else build_fleet(scenario)
    detector = make_detector(settings)
    out: Dict[str, float] = {}
    for pipeline in PIPELINES:
        results = [
            replay_device(d, detector, settings, timing, live_scan=pipeline == "live")
            for d in fleet
        ]
        n = len(results)
        bad = [
            (d, r) for d, r in zip(fleet, results) if d.truth in {"critical", "unsafe"}
        ]
        ok = [(d, r) for d, r in zip(fleet, results) if d.truth == "controls_ok"]
        missed = sum(
            1 for d, r in bad if r.final_level < (3 if d.truth == "critical" else 2)
        )
        out[f"p_alarm_{pipeline}"] = sum(r.final_level >= 2 for r in results) / n
        out[f"p_critical_{pipeline}"] = sum(r.final_level >= 3 for r in results) / n
        out[f"missed_rate_{pipeline}"] = missed / len(bad) if bad else 0.0
        out[f"alarm_rate_controls_ok_{pipeline}"] = (
            sum(r.final_level >= 2 for _, r in ok) / len(ok) if ok else 0.0
        )
        out[f"mean_minutes_to_alarm_{pipeline}"] = (
            sum(
                (
                    r.minutes_to_level2
                    if r.minutes_to_level2 is not None
                    else HORIZON_MINUTES
                )
                for r in results
            )
            / n
        )
        out[f"mean_score_{pipeline}"] = sum(r.final_score for r in results) / n
    return out


def baseline_table() -> Dict[str, Dict[str, float]]:
    """Return the QoIs for every scenario at the shipped settings."""
    params = default_parameters()
    return {s: evaluate(s, params) for s in SCENARIOS}


if __name__ == "__main__":
    table = baseline_table()
    print(json.dumps({"defaults": default_parameters(), "baseline": table}, indent=2))
