"""Tests for the non-elevated security-posture collectors."""

from datetime import datetime, timedelta, timezone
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
    assert posture["os_security_update_age_days"] is None
    assert "agent_file_integrity_digest" in posture


def test_macos_reports_xprotect_enabled(monkeypatch):
    """A macOS host reports the built-in XProtect as enabled and omits counts."""
    _use_platform(monkeypatch, "Darwin")
    monkeypatch.setattr(security_checks, "_run", lambda _argv: None)
    monkeypatch.setattr(security_checks, "_MACOS_XPROTECT_DEFINITION_PATHS", ())
    posture = security_checks.collect_security_posture()
    assert posture["av_status"] == "yes"
    assert posture["av_real_time_protection"] == "unknown"
    assert posture["av_definitions_age_days"] is None
    assert posture["active_threat_count"] is None
    assert posture["firewall_status"] == "unknown"


def test_macos_reports_xprotect_daemon_and_definitions_age(monkeypatch):
    """The macOS host reports xprotectd state and XProtect receipt age."""
    _use_platform(monkeypatch, "Darwin")
    install_time = 1_797_582_868
    now = install_time + (11 * 86400) + 3600

    def fake_run(argv, **_kwargs):
        if argv[:2] == ["pgrep", "-x"]:
            return "571"
        if argv == ["pkgutil", "--pkgs"]:
            return (
                "com.apple.pkg.XProtectPlistConfigData_10_15.16U4468\n"
                "com.apple.pkg.Other\n"
            )
        if argv[:2] == ["pkgutil", "--pkg-info"]:
            return f"install-time: {install_time}"
        return None

    monkeypatch.setattr(security_checks, "_run", fake_run)
    monkeypatch.setattr(security_checks.time, "time", lambda: now)

    posture = security_checks._collect_macos()

    assert posture["av_status"] == "yes"
    assert posture["av_real_time_protection"] == "yes"
    assert posture["av_definitions_age_days"] == 11
    assert posture["active_threat_count"] is None


def test_macos_definitions_age_falls_back_to_resource_mtime(monkeypatch, tmp_path):
    """Without pkgutil receipts, XProtect resource mtimes give the age."""
    meta = tmp_path / "XProtect.meta.plist"
    meta.write_text("definitions")
    now = time.time()
    stamp = now - (4 * 86400)
    os.utime(meta, (stamp, stamp))
    monkeypatch.setattr(security_checks, "_run", lambda _argv, **_kw: None)
    monkeypatch.setattr(security_checks, "_MACOS_XPROTECT_DEFINITION_PATHS", (meta,))
    monkeypatch.setattr(security_checks.time, "time", lambda: now)
    assert security_checks._collect_macos_av_definitions_age() == 4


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


def test_collect_security_posture_omits_slow_checks(monkeypatch):
    """Fast cycles omit slow checks so cached values are preserved."""
    _use_platform(monkeypatch, "Plan9")
    posture = security_checks.collect_security_posture(include_slow=False)
    assert "firewall_status" not in posture
    assert "os_security_update_age_days" not in posture
    assert "agent_file_integrity_digest" not in posture
    assert "disk_encryption_status" not in posture
    assert "secure_boot_status" not in posture
    assert "pending_reboot" not in posture
    assert "pending_update_count" not in posture
    assert "clock_skew_seconds" not in posture
    assert "packet_loss_percent" not in posture
    assert "smart_disk_status" not in posture
    assert "thermal_throttling" not in posture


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


def test_windows_firewall_string_true_maps_to_yes(monkeypatch):
    """A GpoBoolean serialised as a string still maps to yes."""
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv: json.dumps({"enabled": "True"})
    )
    assert security_checks._collect_firewall("windows") == "yes"


def test_windows_firewall_string_false_maps_to_no(monkeypatch):
    """A GpoBoolean serialised as a string still maps to no."""
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv: json.dumps({"enabled": "False"})
    )
    assert security_checks._collect_firewall("windows") == "no"


def test_windows_firewall_empty_output_is_unknown(monkeypatch):
    """No PowerShell output (cmdlet missing or $null profile) degrades to unknown."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "")
    assert security_checks._collect_firewall("windows") == "unknown"


def test_yes_no_accepts_string_booleans():
    """_yes_no tolerates the string forms PowerShell may emit."""
    assert security_checks._yes_no(True) == "yes"
    assert security_checks._yes_no(False) == "no"
    assert security_checks._yes_no("True") == "yes"
    assert security_checks._yes_no("False") == "no"
    assert security_checks._yes_no("true") == "yes"
    assert security_checks._yes_no("false") == "no"
    assert security_checks._yes_no("not-a-bool") == "unknown"
    assert security_checks._yes_no(None) == "unknown"


def test_windows_disk_encryption_all_on(monkeypatch):
    """All volumes BitLocker-protected maps to yes."""
    monkeypatch.setattr(
        security_checks,
        "_run",
        lambda _argv: json.dumps({"on": 2, "off": 0, "unknown": 0}),
    )
    assert security_checks._collect_disk_encryption("windows") == "yes"


def test_windows_disk_encryption_all_off(monkeypatch):
    """All volumes explicitly unprotected maps to no."""
    monkeypatch.setattr(
        security_checks,
        "_run",
        lambda _argv: json.dumps({"on": 0, "off": 1, "unknown": 0}),
    )
    assert security_checks._collect_disk_encryption("windows") == "no"


def test_windows_disk_encryption_partial(monkeypatch):
    """Some volumes protected and some not maps to partial."""
    monkeypatch.setattr(
        security_checks,
        "_run",
        lambda _argv: json.dumps({"on": 1, "off": 1, "unknown": 0}),
    )
    assert security_checks._collect_disk_encryption("windows") == "partial"


def test_windows_disk_encryption_unreadable_volume_is_unknown(monkeypatch):
    """An unreadable ProtectionStatus must not be mislabelled as no."""
    monkeypatch.setattr(
        security_checks,
        "_run",
        lambda _argv: json.dumps({"on": 1, "off": 0, "unknown": 1}),
    )
    assert security_checks._collect_disk_encryption("windows") == "unknown"


def test_windows_disk_encryption_no_volumes_is_unknown(monkeypatch):
    """No readable volumes (e.g. elevation required) degrades to unknown."""
    monkeypatch.setattr(
        security_checks,
        "_run",
        lambda _argv: json.dumps({"on": 0, "off": 0, "unknown": 0}),
    )
    assert security_checks._collect_disk_encryption("windows") == "unknown"


def test_windows_disk_encryption_falls_back_to_elevation(monkeypatch):
    """A non-elevated unknown retries through the elevated posture op."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "")
    monkeypatch.setattr(
        "homepot.agent.utils.elevation.collect_posture",
        lambda: {
            "disk_encryption": {"on": 2, "off": 0, "unknown": 0},
            "thermal_throttling": "no",
        },
    )
    assert security_checks._collect_disk_encryption("windows") == "yes"


def test_windows_disk_encryption_elevation_unavailable_is_unknown(monkeypatch):
    """An unavailable elevation helper still degrades to unknown."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "")
    monkeypatch.setattr("homepot.agent.utils.elevation.collect_posture", lambda: None)
    assert security_checks._collect_disk_encryption("windows") == "unknown"


def test_windows_thermal_throttling_uses_elevation(monkeypatch):
    """Windows thermal throttling reads the elevated posture result."""
    monkeypatch.setattr(
        "homepot.agent.utils.elevation.collect_posture",
        lambda: {"thermal_throttling": "yes"},
    )
    assert security_checks._collect_thermal_throttling("windows") == "yes"


def test_windows_thermal_throttling_elevation_unavailable_is_unknown(monkeypatch):
    """No elevated result degrades thermal throttling to unknown."""
    monkeypatch.setattr("homepot.agent.utils.elevation.collect_posture", lambda: None)
    assert security_checks._collect_thermal_throttling("windows") == "unknown"


def test_windows_secure_boot_enabled(monkeypatch):
    """A registry value of 1 maps to yes."""
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv: json.dumps({"enabled": True})
    )
    assert security_checks._collect_secure_boot("windows") == "yes"


def test_windows_secure_boot_disabled(monkeypatch):
    """A registry value of 0 maps to no."""
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv: json.dumps({"enabled": False})
    )
    assert security_checks._collect_secure_boot("windows") == "no"


def test_windows_secure_boot_no_output_is_unknown(monkeypatch):
    """No registry output (missing key) degrades to unknown."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "")
    assert security_checks._collect_secure_boot("windows") == "unknown"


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


def _iso_days_ago(days: int) -> str:
    """Return an ISO timestamp exactly ``days`` days in the past (UTC)."""
    moment = datetime.now(timezone.utc) - timedelta(days=days)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_windows_update_age_from_newest_hotfix(monkeypatch):
    """Windows reports the age of the newest installed hotfix."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: _iso_days_ago(5))
    assert security_checks._collect_os_update_age("windows") == 5


def test_windows_update_age_unparseable_is_unknown(monkeypatch):
    """An unparseable hotfix date degrades to unknown."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "not-a-date")
    assert security_checks._collect_os_update_age("windows") is None


def test_macos_update_age_from_install_history(monkeypatch):
    """Report the newest macOS OS/security install, ignoring app installs."""
    old_app = _iso_days_ago(200)
    recent_os = _iso_days_ago(7)
    payload = {
        "SPInstallHistoryDataType": [
            {"_name": "Some App", "install_date": old_app},
            {"_name": "macOS 15.1", "install_date": recent_os},
        ]
    }
    monkeypatch.setattr(security_checks, "_run", lambda _argv: json.dumps(payload))
    assert security_checks._collect_os_update_age("darwin") == 7


def test_macos_update_age_ignores_app_installs(monkeypatch):
    """App-only install history yields an unknown OS update age."""
    payload = {
        "SPInstallHistoryDataType": [
            {"_name": "Some App", "install_date": _iso_days_ago(3)}
        ]
    }
    monkeypatch.setattr(security_checks, "_run", lambda _argv: json.dumps(payload))
    assert security_checks._collect_os_update_age("darwin") is None


def test_linux_update_age_from_apt_history(monkeypatch):
    """Debian-family hosts use the newest apt ``End-Date``."""
    moment = datetime.now(timezone.utc) - timedelta(days=3)
    end_date = moment.strftime("%Y-%m-%d  %H:%M:%S")
    apt_log = security_checks._APT_HISTORY_LOGS[0]

    def fake_read(path, *_args, **_kwargs):
        if path == apt_log:
            return f"Start-Date: x\nEnd-Date: {end_date}\nCommandline: apt upgrade\n"
        return None

    monkeypatch.setattr(security_checks, "_read_log_tail", fake_read)
    assert security_checks._collect_os_update_age("linux") == 3


def test_linux_update_age_from_pacman_log(monkeypatch):
    """Arch hosts use the newest pacman transaction timestamp."""
    moment = datetime.now(timezone.utc) - timedelta(days=2)
    stamp = moment.strftime("%Y-%m-%dT%H:%M:%S+0000")

    def fake_read(path, *_args, **_kwargs):
        if path == security_checks._PACMAN_LOG:
            return f"[{stamp}] [ALPM] upgraded linux\n"
        return None

    monkeypatch.setattr(security_checks, "_read_log_tail", fake_read)
    assert security_checks._collect_os_update_age("linux") == 2


def test_linux_update_age_without_logs_is_unknown(monkeypatch):
    """No readable package-manager log means unknown, not zero."""
    monkeypatch.setattr(security_checks, "_read_log_tail", lambda *_a, **_k: None)
    monkeypatch.setattr(
        security_checks, "_APT_HISTORY_LOGS", (security_checks.Path("/nope"),)
    )
    monkeypatch.setattr(
        security_checks, "_DPKG_LOG", security_checks.Path("/nope-dpkg")
    )
    monkeypatch.setattr(
        security_checks, "_PACMAN_LOG", security_checks.Path("/nope-pacman")
    )
    monkeypatch.setattr(security_checks, "_DNF_LOG", security_checks.Path("/nope-dnf"))
    assert security_checks._collect_os_update_age("linux") is None


def test_update_age_unknown_on_unsupported_platform():
    """An unsupported OS reports an unknown OS update age."""
    assert security_checks._collect_os_update_age("Plan9") is None


def _write_agent_package(root):
    """Create a minimal agent package tree for integrity tests."""
    agent_dir = root / "agent"
    agent_dir.mkdir()
    (agent_dir / "alpha.py").write_text("print('alpha')\n")
    (agent_dir / "beta.py").write_text("print('beta')\n")
    (agent_dir / "agent-config.json").write_text("{}\n")
    return agent_dir


def test_source_agent_integrity_digest_is_stable(monkeypatch, tmp_path):
    """The source digest covers the agent package and is deterministic."""
    agent_dir = _write_agent_package(tmp_path)
    monkeypatch.setattr(security_checks, "_AGENT_PACKAGE_DIR", agent_dir)
    monkeypatch.setattr(
        security_checks, "_AGENT_CONFIG_FILE", agent_dir / "agent-config.json"
    )

    first = security_checks._collect_agent_integrity()
    second = security_checks._collect_agent_integrity()

    assert first == second
    assert first["agent_file_integrity_scope"] == "source"
    assert first["agent_file_integrity_file_count"] == 3
    assert len(first["agent_file_integrity_digest"]) == 64


def test_source_agent_integrity_changes_with_file_content(monkeypatch, tmp_path):
    """Changing an agent file changes the aggregate digest."""
    agent_dir = _write_agent_package(tmp_path)
    monkeypatch.setattr(security_checks, "_AGENT_PACKAGE_DIR", agent_dir)
    monkeypatch.setattr(
        security_checks, "_AGENT_CONFIG_FILE", agent_dir / "agent-config.json"
    )

    before = security_checks._collect_agent_integrity()["agent_file_integrity_digest"]
    (agent_dir / "alpha.py").write_text("print('tampered')\n")
    after = security_checks._collect_agent_integrity()["agent_file_integrity_digest"]

    assert before != after


def test_frozen_agent_integrity_hashes_executable(monkeypatch, tmp_path):
    """A frozen agent hashes its executable."""
    executable = tmp_path / "homepot-agent"
    executable.write_bytes(b"frozen-binary")
    monkeypatch.setattr(security_checks.sys, "frozen", True, raising=False)
    monkeypatch.setattr(security_checks.sys, "executable", str(executable))

    posture = security_checks._collect_agent_integrity()

    assert posture["agent_file_integrity_scope"] == "frozen"
    assert posture["agent_file_integrity_file_count"] == 1
    assert posture["agent_file_integrity_digest"] == security_checks._hash_file(
        executable
    )


def test_frozen_agent_integrity_without_executable_is_unknown(monkeypatch):
    """A frozen agent with no executable path reports unknown."""
    monkeypatch.setattr(security_checks.sys, "frozen", True, raising=False)
    monkeypatch.setattr(security_checks.sys, "executable", "")

    posture = security_checks._collect_agent_integrity()

    assert posture["agent_file_integrity_scope"] == "frozen"
    assert posture["agent_file_integrity_digest"] is None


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
            "os_security_update_age_days": 12,
            "agent_file_integrity_digest": "a" * 64,
            "agent_file_integrity_scope": "source",
            "agent_file_integrity_file_count": 7,
            "disk_encryption_status": "no",
            "secure_boot_status": "yes",
            "pending_reboot": "yes",
            "pending_update_count": 3,
            "app_service_status": "stopped",
            "app_service_name": "pos",
            "clock_skew_seconds": 400,
            "wifi_band": "5GHz",
            "wifi_channel": 36,
            "network_interface_errors": 2,
            "packet_loss_percent": 1.5,
            "network_quality_status": "fair",
            "smart_disk_status": "warning",
            "thermal_throttling": "yes",
        }
    }

    _apply_security_metrics(payload, agent_state)

    assert payload["av_status"] == "yes"
    assert payload["av_real_time_protection"] == "no"
    assert "av_definitions_age_days" not in payload
    assert payload["active_threat_count"] == 0
    assert payload["firewall_status"] == "no"
    assert payload["os_security_update_age_days"] == 12
    assert payload["agent_file_integrity_digest"] == "a" * 64
    assert payload["agent_file_integrity_scope"] == "source"
    assert payload["agent_file_integrity_file_count"] == 7
    assert payload["disk_encryption_status"] == "no"
    assert payload["secure_boot_status"] == "yes"
    assert payload["pending_reboot"] == "yes"
    assert payload["pending_update_count"] == 3
    assert payload["app_service_status"] == "stopped"
    assert payload["app_service_name"] == "pos"
    assert payload["clock_skew_seconds"] == 400
    assert payload["wifi_band"] == "5GHz"
    assert payload["wifi_channel"] == 36
    assert payload["network_interface_errors"] == 2
    assert payload["packet_loss_percent"] == 1.5
    assert payload["network_quality_status"] == "fair"
    assert payload["smart_disk_status"] == "warning"
    assert payload["thermal_throttling"] == "yes"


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
            "os_security_update_age_days": 9,
        }
    )
    assert "antivirus enabled" in message
    assert "real-time protection enabled" in message
    assert "definitions 5d" in message
    assert "threats 0" in message
    assert "firewall enabled" in message
    assert "updates 9d" in message


def test_format_security_status_uses_plain_words_for_problems():
    """Disabled or absent controls read as words, not raw enum values."""
    from homepot.agent.real_device_agent import _format_security_status

    message = _format_security_status(
        {
            "av_status": "no",
            "av_real_time_protection": "no",
            "firewall_status": "no",
        }
    )
    assert "antivirus disabled" in message
    assert "real-time protection disabled" in message
    assert "firewall disabled" in message

    message = _format_security_status({"av_status": "none"})
    assert "no antivirus" in message


def test_format_security_status_handles_unknown_values():
    """Missing values are reported as unknown, not invented."""
    from homepot.agent.real_device_agent import _format_security_status

    message = _format_security_status({})
    assert "antivirus unknown" in message
    assert "real-time protection unknown" in message
    assert "definitions unknown" in message
    assert "threats unknown" in message
    assert "firewall unknown" in message


def test_format_security_status_includes_integrity_verdict():
    """A server-derived verdict is shown when the cache carries one."""
    from homepot.agent.real_device_agent import _format_security_status

    message = _format_security_status({"agent_file_integrity": "mismatch"})
    assert "integrity mismatch" in message


def test_format_security_status_shows_integrity_digest():
    """Before the server verdict, the summary shows the digest scope/prefix."""
    from homepot.agent.real_device_agent import _format_security_status

    message = _format_security_status(
        {
            "agent_file_integrity_digest": "a" * 64,
            "agent_file_integrity_scope": "source",
        }
    )
    assert "integrity source aaaaaaaa" in message


def test_security_status_level_warns_on_problems():
    """Definite security problems are posted at warning level."""
    from homepot.agent.real_device_agent import _security_status_level

    assert _security_status_level({"av_status": "no"}) == "warning"
    assert _security_status_level({"av_status": "none"}) == "warning"
    assert _security_status_level({"av_real_time_protection": "no"}) == "warning"
    assert _security_status_level({"firewall_status": "no"}) == "warning"
    assert _security_status_level({"disk_encryption_status": "no"}) == "warning"
    assert _security_status_level({"disk_encryption_status": "partial"}) == "warning"
    assert _security_status_level({"secure_boot_status": "no"}) == "warning"
    assert _security_status_level({"pending_reboot": "yes"}) == "warning"
    assert _security_status_level({"app_service_status": "stopped"}) == "warning"
    assert _security_status_level({"clock_skew_seconds": 400}) == "warning"
    assert _security_status_level({"network_quality_status": "poor"}) == "warning"
    assert _security_status_level({"smart_disk_status": "warning"}) == "warning"
    assert _security_status_level({"smart_disk_status": "failing"}) == "warning"
    assert _security_status_level({"thermal_throttling": "yes"}) == "warning"
    assert _security_status_level({"active_threat_count": 2}) == "warning"


def test_security_status_level_info_when_healthy():
    """Healthy or unknown posture is posted at info level."""
    from homepot.agent.real_device_agent import _security_status_level

    assert _security_status_level({}) == "info"
    assert (
        _security_status_level({"av_status": "yes", "firewall_status": "yes"}) == "info"
    )


# --- pending reboot ---------------------------------------------------------


def test_windows_pending_reboot_yes(monkeypatch):
    """A true pending flag maps to yes."""
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv: json.dumps({"pending": True})
    )
    assert security_checks._collect_pending_reboot("windows") == "yes"


def test_windows_pending_reboot_no(monkeypatch):
    """A false pending flag maps to no."""
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv: json.dumps({"pending": False})
    )
    assert security_checks._collect_pending_reboot("windows") == "no"


def test_macos_pending_reboot_yes(monkeypatch):
    """A softwareupdate listing mentioning restart maps to yes."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv, **kw: "Restart required")
    assert security_checks._collect_pending_reboot("darwin") == "yes"


def test_macos_pending_reboot_no(monkeypatch):
    """A softwareupdate listing without restart maps to no."""
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv, **kw: "No new software available"
    )
    assert security_checks._collect_pending_reboot("darwin") == "no"


def test_linux_pending_reboot_no_without_indicator(monkeypatch):
    """Absence of the reboot-required file and helper maps to no."""

    class _NoPath:
        def __init__(self, *_args, **_kwargs):
            pass

        def is_file(self):
            return False

        def exists(self):
            return False

    monkeypatch.setattr(security_checks, "Path", _NoPath)
    monkeypatch.setattr(security_checks.shutil, "which", lambda _name: None)
    assert security_checks._collect_pending_reboot("linux") == "no"


def test_linux_pending_reboot_yes_with_indicator(monkeypatch):
    """Presence of the reboot-required file maps to yes."""

    class _YesPath:
        def __init__(self, *_args, **_kwargs):
            pass

        def is_file(self):
            return True

        def exists(self):
            return True

    monkeypatch.setattr(security_checks, "Path", _YesPath)
    assert security_checks._collect_pending_reboot("linux") == "yes"


# --- pending update count ---------------------------------------------------


def test_windows_pending_update_count(monkeypatch):
    """A numeric Windows update count is parsed to an int."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "5")
    assert security_checks._collect_pending_update_count("windows") == 5


def test_windows_pending_update_count_none_on_failure(monkeypatch):
    """A failed Windows update search degrades to None."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: None)
    assert security_checks._collect_pending_update_count("windows") is None


# --- app service ------------------------------------------------------------


def test_windows_app_service_running(monkeypatch):
    """A Windows Running status maps to running."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "Running")
    assert security_checks._collect_app_service_status("windows", "srv") == "running"


def test_windows_app_service_stopped(monkeypatch):
    """A Windows Stopped status maps to stopped."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "Stopped")
    assert security_checks._collect_app_service_status("windows", "srv") == "stopped"


def test_app_service_unknown_without_configured_name():
    """No monitored service name means unknown, not stopped."""
    assert security_checks._collect_app_service_status("windows", None) == "unknown"


def test_macos_app_service_running(monkeypatch):
    """A non-empty pgrep result maps to running."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv, **kw: "1234")
    assert security_checks._collect_app_service_status("darwin", "srv") == "running"


def test_macos_app_service_stopped(monkeypatch):
    """An empty pgrep result maps to stopped."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv, **kw: "")
    assert security_checks._collect_app_service_status("darwin", "srv") == "stopped"


# --- SMART disk -------------------------------------------------------------


def test_windows_smart_disk_healthy(monkeypatch):
    """A Healthy physical disk maps to healthy."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "Healthy")
    assert security_checks._collect_smart_disk("windows") == "healthy"


def test_windows_smart_disk_failing(monkeypatch):
    """An Unhealthy physical disk maps to failing."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "Unhealthy")
    assert security_checks._collect_smart_disk("windows") == "failing"


def test_macos_smart_disk_healthy(monkeypatch):
    """A Verified SMART status maps to healthy."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "SMART Status: Verified")
    assert security_checks._collect_smart_disk("darwin") == "healthy"


# --- thermal throttling -----------------------------------------------------


def test_macos_thermal_throttling_yes(monkeypatch):
    """A reduced CPU speed limit maps to yes."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "cpu_speed_limit: 50")
    assert security_checks._collect_thermal_throttling("darwin") == "yes"


def test_macos_thermal_throttling_no(monkeypatch):
    """A full CPU speed limit maps to no."""
    monkeypatch.setattr(security_checks, "_run", lambda _argv: "cpu_speed_limit: 100")
    assert security_checks._collect_thermal_throttling("darwin") == "no"


def test_macos_thermal_pressure_parser():
    """Powermetrics thermal pressure levels map to yes/no."""
    assert (
        security_checks._parse_macos_thermal_pressure("Current pressure level: Nominal")
        == "no"
    )
    assert (
        security_checks._parse_macos_thermal_pressure("Current pressure level: Heavy")
        == "yes"
    )
    assert security_checks._parse_macos_thermal_pressure("") is None


def test_macos_thermal_throttling_powermetrics_fallback(monkeypatch):
    """Apple Silicon falls back to powermetrics pressure when root."""
    pmset_output = (
        "Note: No thermal warning level has been recorded\n"
        "Note: No CPU power status has been recorded\n"
    )

    def fake_run(argv, **_kwargs):
        if argv[:2] == ["pmset", "-g"]:
            return pmset_output
        if argv and argv[0] == "powermetrics":
            return "Current pressure level: Nominal"
        return None

    monkeypatch.setattr(security_checks.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(
        security_checks.shutil, "which", lambda name: "/usr/bin/powermetrics"
    )
    monkeypatch.setattr(security_checks, "_run", fake_run)
    assert security_checks._collect_thermal_throttling("darwin") == "no"


def test_macos_thermal_throttling_powermetrics_unprivileged_unknown(monkeypatch):
    """Unprivileged runs stay unknown rather than invoking powermetrics."""
    monkeypatch.setattr(security_checks.os, "geteuid", lambda: 501, raising=False)
    monkeypatch.setattr(
        security_checks, "_run", lambda _argv, **_kw: "No CPU power status"
    )
    assert security_checks._collect_thermal_throttling("darwin") == "unknown"


# --- network quality --------------------------------------------------------


def test_macos_wifi_band_and_channel_from_current_network(monkeypatch):
    """Modern macOS system_profiler JSON yields band and channel."""
    sample = json.dumps(
        {
            "SPAirPortDataType": [
                {
                    "spairport_airport_interfaces": [
                        {
                            "_name": "en0",
                            "spairport_current_network_information": {
                                "spairport_network_channel": "40 (5GHz, 160MHz)"
                            },
                        }
                    ]
                }
            ]
        }
    )
    monkeypatch.setattr(security_checks, "_run", lambda _argv: sample)
    assert security_checks._collect_wifi("darwin") == ("5GHz", 40)


def test_network_quality_status_good():
    """No errors or loss maps to good."""
    assert security_checks._network_quality_status(0, 0.0) == "good"


def test_network_quality_status_fair():
    """Low errors map to fair."""
    assert security_checks._network_quality_status(5, None) == "fair"


def test_network_quality_status_poor():
    """High errors map to poor."""
    assert security_checks._network_quality_status(50, None) == "poor"


def test_network_quality_status_unknown():
    """No measurements map to unknown."""
    assert security_checks._network_quality_status(None, None) == "unknown"


# --- clock skew -------------------------------------------------------------


def test_clock_skew_unknown_without_backend_url():
    """Without a backend URL, clock skew degrades to None."""
    assert security_checks._collect_clock_skew({}) is None
    assert security_checks._collect_clock_skew(None) is None


def test_clock_skew_reads_backend_date_header(monkeypatch):
    """A backend Date header yields an integer clock skew in seconds."""
    import urllib.request

    class _Response:
        headers = {"Date": "Tue, 29 Dec 2026 09:53:47 GMT"}

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda *args, **kwargs: _Response())
    skew = security_checks._collect_clock_skew(
        {"backend_url": "https://homepot.cabera.com"}
    )
    assert isinstance(skew, int)
