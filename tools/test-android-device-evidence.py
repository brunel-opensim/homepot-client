"""Tests for the Android device evidence collector script."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any, Dict, Sequence, Tuple

import pytest

SCRIPT_PATH = Path(__file__).with_name("android-device-evidence.py")


def load_module() -> ModuleType:
    """Load the script as a module for direct testing."""
    spec = importlib.util.spec_from_file_location(
        "android_device_evidence", SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class FakeAdb:
    """Return canned adb output keyed by command arguments."""

    def __init__(
        self,
        module: ModuleType,
        overrides: Dict[Tuple[str, ...], Any] | None = None,
    ) -> None:
        """Store the loaded module and optional canned responses."""
        self.module = module
        self.overrides = overrides or {}
        self.calls: list[Tuple[str, ...]] = []

    def text(
        self,
        adb: str,
        serial: str | None,
        args: Sequence[str],
        timeout: int = 30,
    ) -> Any:
        """Return a text adb result for the requested command."""
        key = tuple(args)
        self.calls.append(key)
        if key in self.overrides:
            value = self.overrides[key]
            if isinstance(value, self.module.AdbResult):
                return value
            return self.module.AdbResult(key, 0, str(value), "")
        if key == ("devices",):
            return self.module.AdbResult(
                key, 0, "List of devices attached\nSERIAL\tdevice\n", ""
            )
        if key == ("shell", "getprop"):
            return self.module.AdbResult(
                key,
                0,
                "[ro.product.manufacturer]: [Google]\n"
                "[ro.product.brand]: [google]\n"
                "[ro.product.model]: [Pixel 8]\n"
                "[ro.build.version.release]: [14]\n"
                "[ro.build.version.sdk]: [34]\n"
                "[ro.build.version.security_patch]: [2026-11-05]\n"
                "[ro.build.fingerprint]: [google/husky/husky:14/AP2A/123:user/release-keys]\n"
                "[ro.build.type]: [release]\n"
                "[ro.debuggable]: [0]\n"
                "[ro.product.cpu.abi]: [arm64-v8a]\n"
                "[sys.boot_completed]: [1]\n",
                "",
            )
        if key == ("shell", "dumpsys", "package", "com.homepot.agent"):
            return self.module.AdbResult(
                key,
                0,
                "Package [com.homepot.agent] (abc):\n"
                "  userId=10200\n"
                "  pkgFlags=[ DEBUGGABLE HAS_CODE ALLOW_CLEAR_USER_DATA ]\n"
                "  codePath=/data/app/~~abc/com.homepot.agent-def/base.apk\n"
                "  resourcePath=/data/app/~~abc/com.homepot.agent-def/base.apk\n"
                "  versionCode=30060 minSdk=24 targetSdk=37\n"
                "  versionName=0.3.60\n"
                "  dataDir=/data/user/0/com.homepot.agent\n"
                "  firstInstallTime=2026-12-19 10:00:00\n"
                "  lastUpdateTime=2026-12-20 10:00:00\n"
                "  Receivers:\n"
                "    com.homepot.agent/.BootReceiver\n"
                "  Services:\n"
                "    com.homepot.agent/.HomepotAgentService\n",
                "",
            )
        if key == ("shell", "pidof", "com.homepot.agent"):
            return self.module.AdbResult(key, 0, "1234\n", "")
        if key == ("shell", "ps", "-A"):
            return self.module.AdbResult(
                key,
                0,
                "u0_a200 1234 700 0 0 0 0 S com.homepot.agent\n"
                "u0_a200 1235 700 0 0 0 0 S com.homepot.agent:agent\n",
                "",
            )
        if key == ("shell", "dumpsys", "activity", "processes"):
            return self.module.AdbResult(
                key,
                0,
                "  pid=1234 process=com.homepot.agent\n"
                "  pid=1235 process=com.homepot.agent:agent\n",
                "",
            )
        if key == ("shell", "dumpsys", "activity", "services", "com.homepot.agent"):
            return self.module.AdbResult(
                key,
                0,
                "ServiceRecord{abc com.homepot.agent/.HomepotAgentService} "
                "isForeground=true\n",
                "",
            )
        if key == (
            "shell",
            "dumpsys",
            "activity",
            "service",
            "com.homepot.agent/.HomepotAgentService",
        ):
            return self.module.AdbResult(
                key, 0, "ServiceRecord details isForeground=true\n", ""
            )
        if key == (
            "shell",
            "dumpsys",
            "notification",
            "--noredact",
        ):
            return self.module.AdbResult(
                key,
                0,
                "NotificationRecord com.homepot.agent id=1\n"
                "  channel=homepot-agent\n"
                "  text=HOMEPOT Agent running\n",
                "",
            )
        if key == ("shell", "dumpsys", "deviceidle"):
            return self.module.AdbResult(
                key,
                0,
                "mScreenOn=true\nmCharging=true\n"
                "mState=ACTIVE\nmLightState=INACTIVE\n",
                "",
            )
        if key == ("shell", "dumpsys", "deviceidle", "whitelist"):
            return self.module.AdbResult(
                key, 0, "system-excidle,com.homepot.agent,10200\n", ""
            )
        if key == ("shell", "am", "get-standby-bucket", "com.homepot.agent"):
            return self.module.AdbResult(key, 0, "10\n", "")
        if key == ("shell", "dumpsys", "power"):
            return self.module.AdbResult(
                key, 0, "mWakefulness=Awake\nDisplay Power: state=ON\n", ""
            )
        if key == ("shell", "dumpsys", "battery"):
            return self.module.AdbResult(
                key,
                0,
                "Current Battery Service state:\n"
                "  AC powered: false\n"
                "  USB powered: true\n"
                "  Wireless powered: false\n"
                "  status: 2\n"
                "  level: 88\n",
                "",
            )
        if key == ("shell", "settings", "get", "global", "airplane_mode_on"):
            return self.module.AdbResult(key, 0, "0\n", "")
        if key == ("shell", "settings", "get", "global", "wifi_on"):
            return self.module.AdbResult(key, 0, "1\n", "")
        if key == ("shell", "settings", "get", "global", "mobile_data"):
            return self.module.AdbResult(key, 0, "1\n", "")
        if key == ("shell", "dumpsys", "connectivity"):
            return self.module.AdbResult(
                key,
                0,
                "Active default network: 100\n"
                "NetworkAgentInfo{network{100} handle{1} ni{WIFI} "
                "nc{[ Transports: WIFI Capabilities: VALIDATED CONNECTED ]}}\n",
                "",
            )
        if key == ("shell", "settings", "get", "global", "boot_count"):
            return self.module.AdbResult(key, 0, "42\n", "")
        if key == ("shell", "cat", "/proc/uptime"):
            return self.module.AdbResult(key, 0, "1000.50 900.00\n", "")
        if key == ("shell", "date"):
            return self.module.AdbResult(key, 0, "Sun Dec 20 22:00:00 UTC 2026\n", "")
        if key[:2] == ("logcat", "-d"):
            if "-b" in key and "crash" in key:
                return self.module.AdbResult(key, 0, "", "")
            return self.module.AdbResult(
                key,
                0,
                "12-20 22:00:00.000 1234 1234 I HomepotAgent: "
                "heartbeat token=abc123456789 api_key=AIzaSyA1234567890abcdef\n"
                "12-20 22:00:00.500 1234 1234 I HomepotAgent: "
                '{"api_key": "abcdefgh12345678", "token": "quotedtoken9876"}\n'
                "12-20 22:00:00.700 1234 1234 I HomepotFcmService: "
                "FCM push payload received\n"
                "12-20 22:00:01.000 1234 1234 E AndroidRuntime: FATAL EXCEPTION: main\n"
                "12-20 22:00:02.000 1000 1000 I ActivityManager: context line\n"
                "12-20 22:00:03.000 1000 1000 I ActivityManager: far unrelated line\n",
                "",
            )
        if key == (
            "shell",
            "uiautomator",
            "dump",
            "/sdcard/homepot-evidence-ui.xml",
        ):
            return self.module.AdbResult(
                key, 0, "UI hierchary dumped to: /sdcard/homepot-evidence-ui.xml\n", ""
            )
        if key == (
            "exec-out",
            "cat",
            "/sdcard/homepot-evidence-ui.xml",
        ):
            return self.module.AdbResult(
                key,
                0,
                '<hierarchy><node text="Agent Runtime" />'
                '<node text="Online" />'
                '<node text="token=abc123456789" />'
                '<node content-desc="Push: polling fallback" /></hierarchy>',
                "",
            )
        if key == (
            "shell",
            "rm",
            "-f",
            "/sdcard/homepot-evidence-ui.xml",
        ):
            return self.module.AdbResult(key, 0, "", "")
        return self.module.AdbResult(key, 0, "", "")

    def raw(
        self,
        adb: str,
        serial: str | None,
        args: Sequence[str],
        timeout: int = 30,
    ) -> Tuple[int, bytes, str]:
        """Return raw bytes for screenshot commands."""
        key = tuple(args)
        self.calls.append(key)
        if key == ("exec-out", "screencap", "-p"):
            return 0, b"\x89PNG\r\n\x1a\nfake", ""
        return 0, b"", ""


def install_fake(
    monkeypatch: pytest.MonkeyPatch,
    module: ModuleType,
    overrides: Dict[Tuple[str, ...], Any] | None = None,
) -> FakeAdb:
    """Patch the module's adb helpers with the fake runner."""
    fake = FakeAdb(module, overrides)
    monkeypatch.setattr(module, "run_adb", fake.text)
    monkeypatch.setattr(module, "run_adb_bytes", fake.raw)
    monkeypatch.setattr(module, "git_commit", lambda: "cafebabe")
    return fake


def test_redact_handles_quoted_credentials() -> None:
    """JSON and single-quoted key/value credentials are redacted."""
    module = load_module()
    fcm_token = "abcdefghijk123456789:APA91bFCMTOKEN1234567890"
    text = (
        '{"api_key": "abcdefgh12345678", "token": "quotedtoken9876"}\n'
        f'{{"token": "{fcm_token}"}}\n'
        f"token={fcm_token}\n"
        "{'password': 'singlequotedpw'}\n"
        "api_key=unquotedsecret\n"
    )

    redacted = module.redact(text)

    assert "abcdefgh12345678" not in redacted
    assert "quotedtoken9876" not in redacted
    assert fcm_token not in redacted
    assert "APA91bFCMTOKEN" not in redacted
    assert "singlequotedpw" not in redacted
    assert "unquotedsecret" not in redacted
    assert '"api_key": "[REDACTED]"' in redacted
    assert '"token": "[REDACTED]"' in redacted
    assert "'password': '[REDACTED]'" in redacted
    assert "api_key=[REDACTED]" in redacted


def test_parse_network_extracts_state_and_default_network() -> None:
    """Network summary captures offline toggles and active default network."""
    module = load_module()
    parsed = module.parse_network(
        "1\n",
        "0\n",
        "0\n",
        "Active default network: none\n",
    )
    assert parsed == {
        "airplane_mode": "1",
        "wifi_enabled": "0",
        "mobile_data": "0",
        "active_default_network": "none",
    }


def test_parse_battery_combines_charging_sources() -> None:
    """External power is true when any charging source is active."""
    module = load_module()
    plugged = (
        "  AC powered: false\n"
        "  USB powered: false\n"
        "  Wireless powered: true\n"
        "  level: 44\n"
    )
    unplugged = (
        "  AC powered: false\n"
        "  USB powered: false\n"
        "  Wireless powered: false\n"
        "  level: 43\n"
    )

    assert module.parse_battery(plugged)["powered"] == "true"
    assert module.parse_battery(unplugged)["powered"] == "false"


def test_absent_service_output_is_not_reported_as_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 'No services match' response reports the service as stopped."""
    module = load_module()
    absent = "No services match: com.homepot.agent/.HomepotAgentService\n"
    install_fake(
        monkeypatch,
        module,
        overrides={
            ("shell", "dumpsys", "activity", "services", "com.homepot.agent"): absent,
            (
                "shell",
                "dumpsys",
                "activity",
                "service",
                "com.homepot.agent/.HomepotAgentService",
            ): absent,
        },
    )

    summary = module.capture_snapshot(
        "adb",
        "SERIAL",
        tmp_path / "snapshot",
        "reboot",
        module.CaptureOptions(logcat_lines=100, timeout=5),
    )

    assert summary["runtime"]["service_running"] is False
    assert summary["runtime"]["service_foreground"] is False
    assert summary["runtime"]["supervisor_started"] is False


def test_capture_snapshot_writes_evidence_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A snapshot records device, app, runtime, logs, and UI evidence."""
    module = load_module()
    fake = install_fake(monkeypatch, module)
    out_dir = tmp_path / "baseline-20261220T220000Z"

    summary = module.capture_snapshot(
        "adb",
        "SERIAL",
        out_dir,
        "baseline",
        module.CaptureOptions(
            label="pixel8",
            with_ui=True,
            logcat_lines=100,
            timeout=5,
        ),
    )

    assert summary["label"] == "pixel8"
    assert summary["device"]["manufacturer"] == "Google"
    assert summary["device"]["model"] == "Pixel 8"
    assert summary["device"]["android_release"] == "14"
    assert summary["app"]["version_name"] == "0.3.60"
    assert summary["app"]["version_code"] == "30060"
    assert summary["app"]["debuggable"] is True
    assert summary["runtime"]["pids"] == ["1234"]
    assert summary["runtime"]["agent_process_present"] is True
    assert summary["runtime"]["service_running"] is True
    assert summary["runtime"]["service_foreground"] is True
    assert summary["runtime"]["supervisor_started"] is None
    assert summary["boot"]["boot_count"] == 42
    assert summary["boot"]["uptime_seconds"] == 1000.5
    assert summary["standby_bucket"] == "10"
    assert summary["deviceidle"]["state"] == "ACTIVE"
    assert summary["power"]["level"] == "88"
    assert summary["power"]["powered"] == "true"
    assert summary["network"]["airplane_mode"] == "0"
    assert summary["network"]["wifi_enabled"] == "1"
    assert summary["network"]["mobile_data"] == "1"
    assert summary["network"]["active_default_network"] == "100"
    assert (
        "shell",
        "am",
        "start",
        "-W",
        "-n",
        "com.homepot.agent/.MainActivity",
    ) not in fake.calls
    assert "launched" not in summary["ui"]
    assert summary["ui"]["texts"] == [
        "Agent Runtime",
        "Online",
        "token=[REDACTED]",
        "Push: polling fallback",
    ]

    expected_files = {
        "metadata.txt",
        "device-properties.txt",
        "app-package.txt",
        "app-components.txt",
        "processes.txt",
        "services.txt",
        "notifications.txt",
        "deviceidle.txt",
        "standby-bucket.txt",
        "power.txt",
        "network.txt",
        "boot.txt",
        "logcat-filtered.txt",
        "logcat-crash.txt",
        "ui-hierarchy.xml",
        "ui-text.txt",
        "screenshot.png",
        "summary.json",
        "summary.md",
    }
    assert expected_files.issubset({path.name for path in out_dir.iterdir()})

    logcat = (out_dir / "logcat-filtered.txt").read_text(encoding="utf-8")
    assert "HomepotAgent" in logcat
    assert "HomepotFcmService: FCM push payload received" in logcat
    assert "FATAL EXCEPTION" in logcat
    assert "far unrelated line" not in logcat
    assert "abc123456789" not in logcat
    assert "AIzaSyA1234567890abcdef" not in logcat
    assert "abcdefgh12345678" not in logcat
    assert "quotedtoken9876" not in logcat
    assert '"api_key": "[REDACTED]"' in logcat
    assert '"token": "[REDACTED]"' in logcat
    assert "[REDACTED]" in logcat
    assert not (out_dir / "ui-launch.txt").exists()

    report = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert "Android validation evidence: baseline" in report
    assert "Pixel 8" in report
    assert "0.3.60" in report
    assert "- [ ] Device is enrolled and shows online in the Dashboard" in report
    assert "App launch succeeded" not in report
    assert "## Evidence files" in report

    saved = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert saved["repo_commit"] == "cafebabe"
    assert saved["serial"] == "SERIAL"


def test_compare_summaries_reports_reboot_and_update_changes(
    tmp_path: Path,
) -> None:
    """Comparison highlights boot, process, and version changes."""
    module = load_module()
    before = {
        "phase": "baseline",
        "serial": "SERIAL",
        "captured_at": "2026-12-20T22:00:00+00:00",
        "app": {
            "version_name": "0.3.60",
            "version_code": "30060",
            "debuggable": True,
            "first_install_time": "2026-12-19 10:00:00",
            "last_update_time": "2026-12-20 10:00:00",
        },
        "runtime": {
            "pids": ["1234"],
            "agent_process_present": True,
            "service_running": True,
            "service_foreground": True,
        },
        "boot": {
            "boot_count": 42,
            "uptime_seconds": 1000.5,
            "sys_boot_completed": "1",
        },
        "deviceidle": {"state": "ACTIVE", "light_state": "INACTIVE"},
        "standby_bucket": "10",
        "power": {"wakefulness": "Awake", "level": "88", "powered": "true"},
    }
    after = json.loads(json.dumps(before))
    after["phase"] = "reboot"
    after["runtime"]["pids"] = ["2345"]
    after["boot"] = {
        "boot_count": 43,
        "uptime_seconds": 120.0,
        "sys_boot_completed": "1",
    }

    report = module.compare_summaries(before, after)
    assert "| `boot.boot_count` | 42 | 43 | yes |" in report
    assert "| `boot.uptime_seconds` | 1000.5 | 120.0 | yes |" in report
    assert "| `runtime.pids` | 1234 | 2345 | yes |" in report
    assert "| `app.version_name` | 0.3.60 | 0.3.60 | no |" in report
    assert "Changed fields: 3" in report


def test_candidate_apk_summary_hashes_and_reads_certificate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Candidate APK metadata includes SHA-256 and certificate digest."""
    module = load_module()
    apk = tmp_path / "app.apk"
    apk.write_bytes(b"not-a-real-apk")
    monkeypatch.setattr(
        module,
        "verify_apk_signature",
        lambda path: "Signer #1 certificate SHA-256 digest: "
        "AA:BB:CC:DD:EE:FF:00:11\n",
    )

    summary = module.candidate_apk_summary(apk)
    assert summary["path"] == str(apk)
    assert summary["size"] == 14
    assert summary["sha256"] == hashlib.sha256(b"not-a-real-apk").hexdigest()
    assert summary["certificate_sha256"] == "aabbccddeeff0011"
    assert "certificate SHA-256" in summary["signature_output"]


def test_main_creates_timestamped_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The CLI resolves a single connected device and writes a snapshot."""
    module = load_module()
    install_fake(monkeypatch, module)

    exit_code = module.main(
        [
            "--phase",
            "doze",
            "--label",
            "pixel8",
            "--out",
            str(tmp_path),
        ]
    )

    assert exit_code == 0
    snapshots = list(tmp_path.iterdir())
    assert len(snapshots) == 1
    assert snapshots[0].name.startswith("doze-")
    assert (snapshots[0] / "summary.json").is_file()
    output = capsys.readouterr().out
    assert "Evidence:" in output
    assert "Summary:" in output


def test_main_accepts_resilience_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The CLI supports resilience snapshots with the resilience checklist."""
    module = load_module()
    install_fake(monkeypatch, module)

    exit_code = module.main(
        [
            "--phase",
            "resilience",
            "--label",
            "resilience-device",
            "--out",
            str(tmp_path),
        ]
    )

    assert exit_code == 0
    report = next(tmp_path.glob("resilience-*/summary.md")).read_text(encoding="utf-8")
    assert "Android validation evidence: resilience" in report
    assert "Network loss was applied" in report
    assert "Active default network | 100" in report
    assert "Evidence:" in capsys.readouterr().out


def test_main_requires_device(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The CLI fails cleanly when no device is connected."""
    module = load_module()
    monkeypatch.setattr(
        module,
        "run_adb",
        lambda adb, serial, args, timeout=30: module.AdbResult(
            tuple(args), 0, "List of devices attached\n\n", ""
        ),
    )

    assert module.main(["--out", "unused"]) == 2
    assert "No Android device is connected" in capsys.readouterr().err
