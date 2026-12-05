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
    assert posture["firewall_status"] == "unknown"


def test_macos_reports_xprotect_enabled(monkeypatch):
    """A macOS host reports the built-in XProtect as enabled and omits counts."""
    _use_platform(monkeypatch, "Darwin")
    monkeypatch.setattr(security_checks, "_run", lambda _argv: None)
    posture = security_checks.collect_security_posture()
    assert posture["av_status"] == "yes"
    assert posture["av_real_time_protection"] == "unknown"
    assert posture["av_definitions_age_days"] is None
    assert posture["active_threat_count"] is None
    assert posture["firewall_status"] == "unknown"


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


def test_collect_security_posture_omits_slow_firewall_check(monkeypatch):
    """Fast cycles omit the firewall so the cached value is preserved."""
    _use_platform(monkeypatch, "Plan9")
    posture = security_checks.collect_security_posture(include_slow=False)
    assert "firewall_status" not in posture


def test_windows_firewall_enabled(monkeypatch):
    """The Windows Public profile enabled state maps to yes."""
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv: json.dumps({"enabled": True})
    )
    assert security_checks._collect_firewall("windows") == "yes"


def test_windows_firewall_disabled(monkeypatch):
    """A disabled Windows Public profile maps to no."""
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv: json.dumps({"enabled": False})
    )
    assert security_checks._collect_firewall("windows") == "no"


def test_windows_firewall_unparseable_is_unknown(monkeypatch):
    """A broken PowerShell response degrades to unknown."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "not-json")
    assert security_checks._collect_firewall("windows") == "unknown"


def test_macos_firewall_enabled(monkeypatch):
    """The socketfilterfw enabled state maps to yes."""
    monkeypatch.setattr(
        security_checks,
        "_run",
        lambda _argv: "Firewall is enabled. (State = 1)",
    )
    assert security_checks._collect_firewall("darwin") == "yes"


def test_macos_firewall_disabled(monkeypatch):
    """The socketfilterfw disabled state maps to no."""
    monkeypatch.setattr(
        security_checks,
        "_run",
        lambda _argv: "Firewall is disabled. (State = 0)",
    )
    assert security_checks._collect_firewall("darwin") == "no"


def test_linux_firewall_active(monkeypatch):
    """An active ufw unit maps to yes."""
    monkeypatch.setattr(
        security_checks.shutil,
        "which",
        lambda name: "/usr/sbin/ufw" if name == "ufw" else None,
    )
    monkeypatch.setattr(security_checks, "_run", lambda _argv, **_kwargs: "active")
    assert security_checks._collect_firewall("linux") == "yes"


def test_linux_firewall_inactive(monkeypatch):
    """An installed but stopped ufw unit maps to no."""
    monkeypatch.setattr(
        security_checks.shutil,
        "which",
        lambda name: "/usr/sbin/ufw" if name == "ufw" else None,
    )
    monkeypatch.setattr(security_checks, "_run", lambda _argv, **_kwargs: "inactive")
    assert security_checks._collect_firewall("linux") == "no"


def test_linux_firewall_absent_is_unknown(monkeypatch):
    """No recognised firewall backend means unknown, not disabled."""
    monkeypatch.setattr(security_checks.shutil, "which", lambda _name: None)
    assert security_checks._collect_firewall("linux") == "unknown"


def test_linux_firewall_firewalld_active(monkeypatch):
    """The firewalld backend is recognised when ufw is absent."""
    monkeypatch.setattr(
        security_checks.shutil,
        "which",
        lambda name: "/usr/bin/firewall-cmd" if name == "firewall-cmd" else None,
    )
    monkeypatch.setattr(security_checks, "_run", lambda _argv, **_kwargs: "active")
    assert security_checks._collect_firewall("linux") == "yes"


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
            "firewall_status": "no",
        }
    }

    _apply_security_metrics(payload, agent_state)

    assert payload["av_status"] == "yes"
    assert payload["av_real_time_protection"] == "no"
    assert "av_definitions_age_days" not in payload
    assert payload["active_threat_count"] == 0
    assert payload["firewall_status"] == "no"


def test_apply_security_metrics_without_snapshot_is_noop():
    """Telemetry still builds when the security loop has not run yet."""
    from homepot.agent.real_device_agent import _apply_security_metrics

    payload = {"cpu_usage": 10.0}
    _apply_security_metrics(payload, None)
    _apply_security_metrics(payload, {})
    assert payload == {"cpu_usage": 10.0}


def test_format_security_status_includes_all_signals():
    """The Live Logs summary shows every implemented interval check."""
    from homepot.agent.real_device_agent import _format_security_status

    message = _format_security_status(
        {
            "av_status": "yes",
            "av_real_time_protection": "yes",
            "av_definitions_age_days": 5,
            "active_threat_count": 0,
            "firewall_status": "yes",
        }
    )
    assert "av yes" in message
    assert "real-time yes" in message
    assert "definitions 5d" in message
    assert "threats 0" in message
    assert "firewall yes" in message


def test_format_security_status_handles_unknown_values():
    """Missing values are reported as unknown, not invented."""
    from homepot.agent.real_device_agent import _format_security_status

    message = _format_security_status({})
    assert "av unknown" in message
    assert "real-time unknown" in message
    assert "definitions unknown" in message
    assert "threats unknown" in message
    assert "firewall unknown" in message


def test_format_security_status_includes_future_checks():
    """Slow checks already plumbed through the cache are included."""
    from homepot.agent.real_device_agent import _format_security_status

    message = _format_security_status(
        {
            "os_security_update_age_days": 12,
            "agent_file_integrity": "mismatch",
        }
    )
    assert "updates 12d" in message
    assert "integrity mismatch" in message


def test_security_status_level_warns_on_problems():
    """Definite security problems are posted at warning level."""
    from homepot.agent.real_device_agent import _security_status_level

    assert _security_status_level({"av_status": "no"}) == "warning"
    assert _security_status_level({"av_status": "none"}) == "warning"
    assert _security_status_level({"av_real_time_protection": "no"}) == "warning"
    assert _security_status_level({"firewall_status": "no"}) == "warning"
    assert _security_status_level({"active_threat_count": 2}) == "warning"


def test_security_status_level_info_when_healthy():
    """Healthy or unknown posture is posted at info level."""
    from homepot.agent.real_device_agent import _security_status_level

    assert _security_status_level({}) == "info"
    assert (
        _security_status_level({"av_status": "yes", "firewall_status": "yes"}) == "info"
    )
