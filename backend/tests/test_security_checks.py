"""Tests for the non-elevated security-posture collectors."""

import json
import os
import time

from homepot.agent.utils import security_checks


def _use_platform(monkeypatch, name: str) -> None:
    """Force the collector to see a specific operating system."""
    monkeypatch.setattr(security_checks.platform, "system", lambda: name)


def test_unknown_on_unsupported_platform(monkeypatch):
    """An unsupported OS degrades every signal to unknown."""
    _use_platform(monkeypatch, "Plan9")
    posture = security_checks.collect_security_posture()
    assert posture["av_status"] == "unknown"
    assert posture["av_real_time_protection"] == "unknown"
    assert posture["av_definitions_age_days"] is None
    assert posture["active_threat_count"] is None


def test_macos_reports_xprotect_enabled(monkeypatch):
    """A macOS host reports the built-in XProtect as enabled and omits counts."""
    _use_platform(monkeypatch, "Darwin")
    posture = security_checks.collect_security_posture()
    assert posture["av_status"] == "yes"
    assert posture["av_real_time_protection"] == "unknown"
    assert posture["av_definitions_age_days"] is None
    assert posture["active_threat_count"] is None


def test_windows_defender_status_and_threats(monkeypatch):
    """Windows reports Defender state, definitions age, and active threats."""
    _use_platform(monkeypatch, "Windows")
    responses = iter(
        [
            json.dumps(
                {
                    "defender_enabled": True,
                    "real_time_protection": True,
                    "definitions_age_days": 5,
                    "registered_av_count": 1,
                }
            ),
            "3",
        ]
    )
    monkeypatch.setattr(security_checks, "_run", lambda _argv: next(responses))

    posture = security_checks.collect_security_posture()

    assert posture["av_status"] == "yes"
    assert posture["av_real_time_protection"] == "yes"
    assert posture["av_definitions_age_days"] == 5
    assert posture["active_threat_count"] == 3


def test_windows_third_party_av_counts_as_enabled(monkeypatch):
    """A registered third-party antivirus avoids a false 'disabled' signal."""
    _use_platform(monkeypatch, "Windows")
    monkeypatch.setattr(
        security_checks,
        "_run",
        lambda _argv: json.dumps(
            {
                "defender_enabled": False,
                "real_time_protection": False,
                "definitions_age_days": -1,
                "registered_av_count": 1,
            }
        ),
    )

    posture = security_checks.collect_security_posture()

    assert posture["av_status"] == "yes"
    assert posture["av_real_time_protection"] == "unknown"
    assert posture["av_definitions_age_days"] is None
    assert posture["active_threat_count"] is None


def test_windows_unparseable_status_degrades(monkeypatch):
    """A broken PowerShell response never raises or invents a status."""
    _use_platform(monkeypatch, "Windows")
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "not-json")

    posture = security_checks.collect_security_posture()

    assert posture["av_status"] == "unknown"
    assert posture["active_threat_count"] is None


def test_linux_without_engine_reports_none(monkeypatch):
    """A Linux host with no recognised engine reports av_status=none."""
    _use_platform(monkeypatch, "Linux")
    monkeypatch.setattr(security_checks.shutil, "which", lambda _name: None)

    posture = security_checks.collect_security_posture()

    assert posture["av_status"] == "none"
    assert posture["av_real_time_protection"] == "unknown"


def test_linux_clamav_active(monkeypatch, tmp_path):
    """An active ClamAV daemon reports enabled plus signature-database age."""
    _use_platform(monkeypatch, "Linux")
    monkeypatch.setattr(
        security_checks.shutil,
        "which",
        lambda name: "/usr/bin/clamdscan" if name == "clamdscan" else None,
    )
    monkeypatch.setattr(security_checks, "_CLAMAV_DEFINITION_DIR", tmp_path)
    signature = tmp_path / "daily.cvd"
    signature.write_text("signatures")
    five_days_ago = time.time() - (5 * 86400)
    os.utime(signature, (five_days_ago, five_days_ago))
    monkeypatch.setattr(security_checks, "_run", lambda _argv, **_kwargs: "active")

    posture = security_checks.collect_security_posture()

    assert posture["av_status"] == "yes"
    assert posture["av_real_time_protection"] == "yes"
    assert posture["av_definitions_age_days"] == 5
    assert posture["active_threat_count"] is None


def test_linux_clamav_inactive(monkeypatch, tmp_path):
    """An installed but stopped ClamAV daemon reports disabled."""
    _use_platform(monkeypatch, "Linux")
    monkeypatch.setattr(
        security_checks.shutil,
        "which",
        lambda name: "/usr/bin/clamdscan" if name == "clamdscan" else None,
    )
    monkeypatch.setattr(security_checks, "_CLAMAV_DEFINITION_DIR", tmp_path)
    monkeypatch.setattr(security_checks, "_run", lambda _argv, **_kwargs: "inactive")

    posture = security_checks.collect_security_posture()

    assert posture["av_status"] == "no"
    assert posture["av_real_time_protection"] == "no"


def test_linux_mdatp_reports_state(monkeypatch):
    """Defender for Endpoint reports real-time state and definitions age."""
    _use_platform(monkeypatch, "Linux")
    monkeypatch.setattr(
        security_checks.shutil,
        "which",
        lambda name: "/usr/bin/mdatp" if name == "mdatp" else None,
    )

    def fake_run(argv):
        if "real_time_protection_enabled" in argv:
            return "true"
        if "definitions_updated_minutes_ago" in argv:
            return "2880"
        return None

    monkeypatch.setattr(security_checks, "_run", fake_run)

    posture = security_checks.collect_security_posture()

    assert posture["av_status"] == "yes"
    assert posture["av_real_time_protection"] == "yes"
    assert posture["av_definitions_age_days"] == 2


def test_definitions_age_none_when_no_files(tmp_path):
    """No readable signature files means an unknown definitions age."""
    assert security_checks._definitions_age_days(tmp_path, ("*.cvd", "*.cld")) is None


def test_apply_security_metrics_attaches_cached_values():
    """Cached security values are copied into the telemetry payload."""
    from homepot.agent.real_device_agent import _apply_security_metrics

    payload = {"cpu_usage": 10.0}
    agent_state = {
        "security": {
            "av_status": "yes",
            "av_real_time_protection": "no",
            "av_definitions_age_days": None,
            "active_threat_count": 0,
        }
    }

    _apply_security_metrics(payload, agent_state)

    assert payload["av_status"] == "yes"
    assert payload["av_real_time_protection"] == "no"
    assert "av_definitions_age_days" not in payload
    assert payload["active_threat_count"] == 0


def test_apply_security_metrics_without_snapshot_is_noop():
    """Telemetry still builds when the security loop has not run yet."""
    from homepot.agent.real_device_agent import _apply_security_metrics

    payload = {"cpu_usage": 10.0}
    _apply_security_metrics(payload, None)
    _apply_security_metrics(payload, {})
    assert payload == {"cpu_usage": 10.0}
