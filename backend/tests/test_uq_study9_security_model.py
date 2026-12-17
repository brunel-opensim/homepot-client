"""Tests for the Study 9 (security posture) UQ model.

The model replays agent -> telemetry -> scan timing around the real detector
and level rules. These tests pin the timing arithmetic by hand-computed cases
and check that the study stays tied to the live code and config.
"""

import pytest

from ai.anomaly_levels import SCAN_EXTRA_METRIC_KEYS, is_critical_security_finding
from uq.study9_security_posture import security_model as sm


@pytest.fixture
def timing():
    """Shipped cadences: telemetry 30 s, slow every 4 cycles, scan 5 min, 60 min."""
    t = sm.Timing.from_config()
    assert t.telemetry_interval_seconds == 30
    assert t.security_slow_every_cycles == 4
    assert t.scan_interval_seconds == 300
    assert t.persistence_window_seconds == 3600
    return t


@pytest.fixture
def settings():
    """Shipped settings."""
    return sm.Settings.from_dict(sm.default_parameters())


def _device(posture_changes, **phases):
    posture = dict(sm.CLEAN_POSTURE)
    posture.update(posture_changes)
    fields = {
        "cycle_phase": 0.5,
        "slow_phase": 0.0,
        "telemetry_phase": 0.0,
        "scan_phase": 0.0,
    }
    fields.update(phases)
    return sm.Device(posture=posture, truth="test", **fields)


def _replay(device, settings, timing, live=True):
    detector = sm.make_detector(settings)
    return sm.replay_device(device, detector, settings, timing, live_scan=live)


def test_shipped_values_lie_inside_study_ranges():
    """Every shipped setting is inside the range EasyVVUQ samples."""
    defaults = sm.default_parameters()
    assert set(defaults) == set(sm.PARAM_RANGES)
    for name, value in defaults.items():
        low, high = sm.PARAM_RANGES[name]
        assert low <= value <= high, name


def test_persistent_breach_count_rounds_to_integers():
    """The sampled range maps evenly onto the integers 2..6."""
    values = dict(sm.default_parameters())
    for raw, expected in [(1.51, 2), (2.49, 2), (2.51, 3), (6.49, 6)]:
        values["persistent_breach_count"] = raw
        assert sm.Settings.from_dict(values).persistent_breach_count == expected


def test_clean_device_never_breaches(settings, timing):
    """A device with every control on and fresh updates stays at Level 0."""
    for live in (True, False):
        result = _replay(_device({}), settings, timing, live)
        assert result.final_level == 0
        assert result.final_score == 0.0
        assert result.minutes_to_level2 is None


def test_fast_signal_reaches_level_two_after_three_breaches(settings, timing):
    """Real-time off (0.4 x 0.8 = 0.32) needs 3 breaches for Level 2.

    Cycle at 450 s, telemetry at 450 s, scans at 0, 300, 600 ...: first breach
    at 600 s (Level 1), then 900 s, then Level 2 at 1200 s = 20 minutes.
    """
    device = _device({"av_real_time_protection": "no"})
    result = _replay(device, settings, timing)
    assert result.final_level == 2
    assert result.final_score == pytest.approx(0.32)
    assert result.minutes_to_level2 == pytest.approx(20.0)
    assert result.minutes_to_level3 is None


def test_slow_signal_waits_for_the_slow_cycle(settings, timing):
    """Firewall is slow: with the loop at cycle 1 at t=0, the next slow cycle is 3.

    Collected at 450 + 3 x 900 = 3150 s, first scan after it at 3300 s,
    Level 2 at 3900 s = 65 minutes.
    """
    device = _device({"firewall_status": "no"}, slow_phase=0.25)
    result = _replay(device, settings, timing)
    assert result.final_level == 2
    assert result.minutes_to_level2 == pytest.approx(65.0)


def test_active_threat_forces_level_three_at_first_visible_scan(settings, timing):
    """A threat is Level 3 at the first scan that sees it (600 s)."""
    device = _device({"active_threat_count": 1})
    result = _replay(device, settings, timing)
    assert result.final_level == 3
    assert result.minutes_to_level3 == pytest.approx(10.0)
    assert result.minutes_to_level2 == pytest.approx(10.0)


def test_live_scan_drops_keys_it_does_not_forward(settings, timing):
    """Disk encryption is stored but not in SCAN_EXTRA_METRIC_KEYS today."""
    device = _device({"disk_encryption_status": "no"})
    live = _replay(device, settings, timing, live=True)
    full = _replay(device, settings, timing, live=False)
    if "disk_encryption_status" in SCAN_EXTRA_METRIC_KEYS:
        assert live == full
    else:
        assert live.final_level == 0
        assert full.final_level == 2


def test_fleets_are_fixed_and_truth_matches_the_scenario():
    """Same seed, same fleet; each scenario's ground truth is as documented."""
    for scenario in sm.SCENARIOS:
        assert sm.build_fleet(scenario) == sm.build_fleet(scenario)
    truths = {s: {d.truth for d in sm.build_fleet(s)} for s in sm.SCENARIOS}
    assert truths["healthy"] == {"controls_ok"}
    assert truths["linux_no_av"] == {"controls_ok"}
    assert truths["one_control_off"] == {"unsafe"}
    assert truths["layered"] == {"unsafe"}
    assert truths["compromised"] == {"critical"}
    assert truths["silent"] == {"unknown"}
    for device in sm.build_fleet("compromised"):
        assert is_critical_security_finding(device.posture)


def test_evaluate_returns_every_qoi_in_range():
    """All QoIs exist and rates stay within [0, 1]."""
    out = sm.evaluate("one_control_off", sm.default_parameters())
    assert set(out) == set(sm.QOI_COLUMNS)
    for name, value in out.items():
        if name.startswith("mean_minutes"):
            assert 0 <= value <= sm.HORIZON_MINUTES
        else:
            assert 0.0 <= value <= 1.0, name


def test_compromised_devices_always_reach_level_three_at_range_edges():
    """Forced Level 3 holds even at the most lenient corner of the ranges."""
    lenient = {name: low for name, (low, _high) in sm.PARAM_RANGES.items()}
    lenient["critical_score"] = sm.PARAM_RANGES["critical_score"][1]
    lenient["persistent_breach_count"] = sm.PARAM_RANGES["persistent_breach_count"][1]
    lenient["security_interval_seconds"] = sm.PARAM_RANGES["security_interval_seconds"][
        1
    ]
    fleet = sm.build_fleet("compromised", n_devices=40)
    out = sm.evaluate("compromised", lenient, fleet=fleet)
    assert out["missed_rate_live"] == 0.0
    assert out["p_critical_live"] == 1.0


def test_silent_device_is_invisible(settings, timing):
    """All-unknown posture scores 0: the study reports this blind spot."""
    device = sm.build_fleet("silent", n_devices=1)[0]
    assert _replay(device, settings, timing).final_level == 0
