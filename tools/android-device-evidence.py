#!/usr/bin/env python3
"""Collect reproducible evidence from a connected Android device.

The script is the executable half of ``docs/android-device-validation.md`` and
writes snapshots under the git-ignored ``soak-runs/`` directory by default.
It captures device, package, runtime, power, boot, logcat, and optional UI
evidence into a timestamped directory, writes a human-readable ``summary.md``
and machine-readable ``summary.json``, and can compare a snapshot with an
earlier one (for example before and after a reboot).

Usage:
    python tools/android-device-evidence.py --phase baseline --with-ui
    python tools/android-device-evidence.py --phase reboot \
        --previous soak-runs/android-evidence/baseline-...
    python tools/android-device-evidence.py --phase update --apk /path/app.apk

The script only reads from the device. It never starts the agent, changes
Doze settings, installs APKs, or sends backend requests. Those actions are
documented in the runbook so the operator stays in control.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess  # noqa: S404
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

APP_ID = "com.homepot.agent"
AGENT_SERVICE = f"{APP_ID}/.HomepotAgentService"
PHASES = ("baseline", "reboot", "doze", "resilience", "fcm", "update")
DEFAULT_LOG_LINES = 4000

LOG_PATTERNS = (
    re.compile(r"homepot", re.IGNORECASE),
    re.compile(r"chaquopy", re.IGNORECASE),
    re.compile(r"pythonruntime", re.IGNORECASE),
    re.compile(r"agentsupervisor", re.IGNORECASE),
    re.compile(r"agentruntimemanager", re.IGNORECASE),
    re.compile(r"apkupdate", re.IGNORECASE),
    re.compile(r"apkinstall", re.IGNORECASE),
    re.compile(r"apkresult", re.IGNORECASE),
    re.compile(r"packageinstaller", re.IGNORECASE),
    re.compile(r"firebase", re.IGNORECASE),
    re.compile(r"\bfcm\b", re.IGNORECASE),
    re.compile(r"androidruntime", re.IGNORECASE),
    re.compile(r"fatal exception", re.IGNORECASE),
)

SECRET_PATTERNS = (
    (re.compile(r"AIza[0-9A-Za-z_-]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"ya29\.[0-9A-Za-z._-]+"), "[REDACTED_OAUTH_TOKEN]"),
    (
        re.compile(
            r"(?i)(?P<key_quote>[\"']?)\b"
            r"(?P<key>api[_-]?key|token|authorization|bearer|password|secret)"
            r"(?P=key_quote)(?P<separator>\s*[=:]\s*|\s+)"
            r"(?P<value_quote>[\"']?)"
            r"(?P<value>[A-Za-z0-9._\-+/=:]{8,})(?P=value_quote)"
        ),
        r"\g<key_quote>\g<key>\g<key_quote>\g<separator>"
        r"\g<value_quote>[REDACTED]\g<value_quote>",
    ),
)

PHASE_CHECKS: Dict[str, List[str]] = {
    "baseline": [
        "Device is enrolled and shows online in the Dashboard",
        "Device Details OS starts with Android and os_family is android",
        "Capabilities show root_access unsupported, manage_access enabled, and the other four enabled",
        "Push channel shows fcm, or polling fallback is explicitly expected",
        "Agent Runtime shows running with a recent heartbeat",
        "Foreground notification is present and the agent process is :agent",
        "Battery optimization guidance is visible or the app is exempt",
    ],
    "reboot": [
        "Baseline snapshot was captured before rebooting",
        "Device boot_count increased and /proc/uptime reset after reboot",
        "The :agent process and foreground service return without opening the app",
        "A heartbeat or telemetry record appears within the expected interval",
        "BootReceiver and foreground-service log lines are present in logcat",
        "Lock-screen/first-unlock behavior is recorded (direct boot is not supported)",
        "No crash loop or repeated supervisor restart appears in logcat",
    ],
    "doze": [
        "Baseline snapshot was captured while the app was active",
        "Standby bucket was changed only for the test and restored afterwards",
        "Device entered idle or light-idle state during the observation window",
        "Heartbeat and telemetry continue within the configured interval",
        "A queued command is delivered by FCM or polling while idle",
        "Battery optimization guidance matches the observed restriction",
    ],
    "resilience": [
        "Baseline snapshot was captured while the device was online",
        "Network loss was applied and the offline threshold timing was recorded",
        "Network restored and the device returned online",
        "Queued payloads flushed after reconnect without duplicate commands",
        "Wi-Fi to mobile handoff recovery was tested or marked not applicable",
        "Screen off, Doze, force-stop, and ordinary process-kill behavior was recorded",
        "Local agent health and backend reachability were distinguished in app status/events",
        "Reboot and update recovery are linked to their phase evidence",
        "No crash loop or repeated supervisor restart appears in logcat",
    ],
    "fcm": [
        "Device shows an FCM token or a documented polling fallback",
        "Backend FCM credentials are configured for the target project",
        "A visible push notification reaches the device",
        "A data-only command wake-up reaches HomepotFirebaseMessagingService",
        "A command queued while push is unavailable still arrives by polling",
        "No token or credential value appears in shared logs",
    ],
    "update": [
        "Current and candidate APK signing certificates are recorded",
        "Candidate versionCode is higher than the installed versionCode",
        "update_app command reaches a terminal completed or failed state",
        "PackageInstaller confirmation is visible when the app is backgrounded",
        "Installed version matches the candidate after the update",
        "A lower-versionCode rollback is rejected on release builds",
        "The agent restarts and reports heartbeat after the update",
        "Package replacement returned the enabled agent online without opening the app",
    ],
}


class EvidenceError(RuntimeError):
    """Raised when the device cannot be inspected."""


@dataclass(frozen=True)
class AdbResult:
    """Result of one adb invocation."""

    args: Tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        """Return True when adb exited successfully."""
        return self.returncode == 0


@dataclass(frozen=True)
class CaptureOptions:
    """Optional inputs for a snapshot."""

    label: str = "device"
    with_ui: bool = False
    screenshot: bool = True
    verify_signature: bool = False
    candidate_apk: Optional[Path] = None
    logcat_lines: int = DEFAULT_LOG_LINES
    timeout: int = 30


def run_adb(
    adb: str,
    serial: Optional[str],
    args: Sequence[str],
    timeout: int = 30,
) -> AdbResult:
    """Run adb and return captured text output without raising."""
    command = [adb]
    if serial:
        command.extend(["-s", serial])
    command.extend(args)
    try:
        completed = subprocess.run(  # noqa: S603
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return AdbResult(tuple(args), 127, "", f"adb not found: {adb}")
    except subprocess.TimeoutExpired:
        return AdbResult(
            tuple(args), 124, "", f"adb command timed out after {timeout}s"
        )
    return AdbResult(
        tuple(args),
        completed.returncode,
        completed.stdout or "",
        completed.stderr or "",
    )


def run_adb_bytes(
    adb: str,
    serial: Optional[str],
    args: Sequence[str],
    timeout: int = 30,
) -> Tuple[int, bytes, str]:
    """Run adb and return raw bytes, used for screenshots."""
    command = [adb]
    if serial:
        command.extend(["-s", serial])
    command.extend(args)
    try:
        completed = subprocess.run(  # noqa: S603
            command,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return 127, b"", f"adb not found: {adb}"
    except subprocess.TimeoutExpired:
        return 124, b"", f"adb command timed out after {timeout}s"
    return (
        completed.returncode,
        completed.stdout or b"",
        (completed.stderr or b"").decode("utf-8", errors="replace"),
    )


def connected_devices(adb: str) -> List[str]:
    """Return serials of devices in the ``device`` state."""
    result = run_adb(adb, None, ["devices"])
    if not result.ok:
        raise EvidenceError(
            "adb devices failed. Start adb and reconnect the device.\n"
            f"{result.stderr.strip()}"
        )
    serials: List[str] = []
    for line in result.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


def select_serial(adb: str, requested: Optional[str]) -> str:
    """Resolve the target device serial or fail with guidance."""
    serials = connected_devices(adb)
    if requested:
        if requested not in serials:
            raise EvidenceError(
                f"Device {requested!r} is not connected. Connected: {serials or 'none'}"
            )
        return requested
    if not serials:
        raise EvidenceError(
            "No Android device is connected. Enable USB debugging, authorize "
            "the host, and confirm `adb devices` lists the device."
        )
    if len(serials) > 1:
        raise EvidenceError(
            "More than one Android device is connected; pass --serial. "
            f"Connected: {', '.join(serials)}"
        )
    return serials[0]


def render_result(result: AdbResult) -> str:
    """Render an adb result with its command and exit status."""
    command = " ".join(result.args)
    body = result.stdout
    if result.stderr:
        body += result.stderr
    return f"$ adb {command}\nexit={result.returncode}\n\n{body}"


def write_text(path: Path, text: str) -> None:
    """Write text with a trailing newline."""
    path.write_text(text.rstrip() + "\n", encoding="utf-8")


def extract(pattern: str, text: str, group: int = 1) -> Optional[str]:
    """Return the first regex group match, or None."""
    match = re.search(pattern, text, re.MULTILINE)
    return match.group(group) if match else None


def parse_getprop(text: str) -> Dict[str, str]:
    """Parse ``getprop`` output into a key/value map."""
    props: Dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^\[([^\]]+)\]: \[(.*)\]$", line.strip())
        if match:
            props[match.group(1)] = match.group(2)
    return props


def parse_package(text: str) -> Dict[str, Any]:
    """Extract the fields used by the validation report."""
    return {
        "version_name": extract(r"^\s*versionName=(\S+)", text),
        "version_code": extract(r"^\s*versionCode=(\d+)", text),
        "first_install_time": extract(r"^\s*firstInstallTime=(.+)$", text),
        "last_update_time": extract(r"^\s*lastUpdateTime=(.+)$", text),
        "pkg_flags": extract(r"^\s*pkgFlags=\[([^\]]*)\]", text),
        "code_path": extract(r"^\s*codePath=(.+)$", text),
        "data_dir": extract(r"^\s*dataDir=(.+)$", text),
        "debuggable": bool(
            re.search(r"^\s*pkgFlags=\[[^\]]*DEBUGGABLE", text, re.MULTILINE)
        ),
    }


def service_record_present(text: str) -> bool:
    """Return True when dumpsys output contains an actual service record."""
    component = (
        r"(?:com\.homepot\.agent/\.HomepotAgentService"
        r"|com\.homepot\.agent/com\.homepot\.agent\.HomepotAgentService)"
    )
    patterns = (
        re.compile(r"ServiceRecord\{[^}]*" + component + r"[^}]*\}"),
        re.compile(r"^\s*SERVICE\s+" + component + r"\b", re.MULTILINE),
    )
    return any(pattern.search(text) for pattern in patterns)


def parse_runtime(
    pidof_text: str, processes_text: str, services_text: str
) -> Dict[str, Any]:
    """Summarize process and service state for the app."""
    pids = pidof_text.split()
    service_text = services_text.lower()
    service_running = service_record_present(services_text)
    return {
        "pids": pids,
        "app_process_present": bool(pids),
        "agent_process_present": f"{APP_ID}:agent" in processes_text,
        "service_running": service_running,
        "service_foreground": service_running and "isforeground=true" in service_text,
        # The service dump does not expose supervisor state; report unknown
        # while the service exists instead of inferring a stopped supervisor.
        "supervisor_started": None if service_running else False,
    }


def parse_deviceidle(text: str) -> Dict[str, Optional[str]]:
    """Extract Doze state fields."""
    return {
        "state": extract(r"^\s*mState=(\w+)", text),
        "light_state": extract(r"^\s*mLightState=(\w+)", text),
        "screen_on": extract(r"^\s*mScreenOn=(\w+)", text),
        "charging": extract(r"^\s*mCharging=(\w+)", text),
    }


def parse_battery(text: str) -> Dict[str, Optional[str]]:
    """Extract battery level, status, and combined external-power state."""
    sources = [
        extract(r"^\s*AC powered:\s*(\w+)", text),
        extract(r"^\s*USB powered:\s*(\w+)", text),
        extract(r"^\s*Wireless powered:\s*(\w+)", text),
    ]
    known_sources = [source for source in sources if source is not None]
    powered = extract(r"^\s*powered:\s*(\w+)", text)
    if known_sources:
        powered = (
            "true"
            if any(source.lower() == "true" for source in known_sources)
            else "false"
        )
    return {
        "level": extract(r"^\s*level:\s*(\d+)", text),
        "status": extract(r"^\s*status:\s*(\d+)", text),
        "powered": powered,
    }


def parse_power(text: str) -> Dict[str, Optional[str]]:
    """Extract wakefulness and screen state."""
    return {
        "wakefulness": extract(r"^\s*mWakefulness=(\w+)", text),
        "screen_state": extract(r"Display Power: state=(\w+)", text),
    }


def parse_network(
    airplane_text: str,
    wifi_text: str,
    mobile_text: str,
    connectivity_text: str,
) -> Dict[str, Optional[str]]:
    """Extract read-only network state for resilience evidence."""

    def _setting(value: str) -> Optional[str]:
        lines = [line.strip() for line in value.splitlines() if line.strip()]
        return lines[-1] if lines else None

    return {
        "airplane_mode": _setting(airplane_text),
        "wifi_enabled": _setting(wifi_text),
        "mobile_data": _setting(mobile_text),
        "active_default_network": extract(
            r"Active default network:\s*(\S+)", connectivity_text
        ),
    }


def parse_boot(boot_count_text: str, uptime_text: str) -> Dict[str, Any]:
    """Extract boot count and uptime seconds."""
    uptime: Optional[float] = None
    match = re.match(r"\s*([0-9.]+)", uptime_text)
    if match:
        try:
            uptime = float(match.group(1))
        except ValueError:
            uptime = None
    boot_count: Optional[int] = None
    count_match = re.search(r"(\d+)", boot_count_text)
    if count_match:
        try:
            boot_count = int(count_match.group(1))
        except ValueError:
            boot_count = None
    return {"boot_count": boot_count, "uptime_seconds": uptime}


def filter_lines(
    text: str, patterns: Iterable[re.Pattern[str]], context: int = 1
) -> str:
    """Keep lines matching any pattern plus a small context window."""
    lines = text.splitlines()
    keep: set[int] = set()
    for index, line in enumerate(lines):
        if any(pattern.search(line) for pattern in patterns):
            start = max(0, index - context)
            end = min(len(lines), index + context + 1)
            keep.update(range(start, end))
    if not keep:
        return ""
    return "\n".join(lines[index] for index in sorted(keep)) + "\n"


def redact(text: str) -> str:
    """Remove common credential shapes from captured text."""
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def find_apksigner() -> Optional[str]:
    """Locate apksigner from PATH or the Android SDK."""
    found = shutil.which("apksigner")
    if found:
        return found
    sdk_roots = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        str(Path.home() / "Library" / "Android" / "sdk"),
        str(Path.home() / "Android" / "Sdk"),
    ]
    candidates: List[Path] = []
    for root in sdk_roots:
        if not root:
            continue
        candidates.extend(Path(root).glob("build-tools/*/apksigner"))
    if not candidates:
        return None
    return str(sorted(candidates)[-1])


def verify_apk_signature(apk: Path) -> str:
    """Return apksigner or keytool certificate output for a local APK."""
    apksigner = find_apksigner()
    if apksigner:
        completed = subprocess.run(  # noqa: S603
            [apksigner, "verify", "--verbose", "--print-certs", str(apk)],
            capture_output=True,
            text=True,
            check=False,
        )
        return (
            f"$ apksigner verify --verbose --print-certs {apk}\n"
            f"exit={completed.returncode}\n\n"
            f"{completed.stdout}{completed.stderr}"
        )
    keytool = shutil.which("keytool")
    if keytool:
        completed = subprocess.run(  # noqa: S603
            [keytool, "-printcert", "-jarfile", str(apk)],
            capture_output=True,
            text=True,
            check=False,
        )
        return (
            f"$ keytool -printcert -jarfile {apk}\n"
            f"exit={completed.returncode}\n\n"
            f"{completed.stdout}{completed.stderr}"
        )
    return "No apksigner or keytool found; install Android build-tools or a JDK."


def apk_fingerprint(text: str) -> Optional[str]:
    """Extract a SHA-256 certificate digest from apksigner or keytool output."""
    for pattern in (
        r"Signer #1 certificate SHA-256 digest:\s*([0-9a-fA-F:]+)",
        r"SHA256:\s*([0-9A-Fa-f:]+)",
    ):
        match = re.search(pattern, text)
        if match:
            return match.group(1).replace(":", "").lower()
    return None


def candidate_apk_summary(path: Optional[Path]) -> Dict[str, Any]:
    """Describe a local candidate APK without installing it."""
    if path is None:
        return {}
    if not path.is_file():
        return {"path": str(path), "error": "file not found"}
    data = path.read_bytes()
    summary: Dict[str, Any] = {
        "path": str(path),
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    signature = verify_apk_signature(path)
    summary["certificate_sha256"] = apk_fingerprint(signature)
    summary["signature_output"] = signature
    return summary


def pull_installed_apk(
    adb: str, serial: str, out_dir: Path, timeout: int
) -> Dict[str, Any]:
    """Pull the installed base APK and record its certificate."""
    path_result = run_adb(adb, serial, ["shell", "pm", "path", APP_ID], timeout=timeout)
    write_text(out_dir / "installed-apk-path.txt", render_result(path_result))
    remote = None
    for line in path_result.stdout.splitlines():
        if line.startswith("package:"):
            remote = line.split(":", 1)[1].strip()
            break
    if not remote:
        return {"error": "pm path did not return a base APK"}
    local = out_dir / "installed-base.apk"
    pull = run_adb(adb, serial, ["pull", remote, str(local)], timeout=timeout)
    write_text(out_dir / "installed-apk-pull.txt", render_result(pull))
    if not local.is_file():
        return {"error": "adb pull did not produce a local APK"}
    signature = verify_apk_signature(local)
    write_text(out_dir / "installed-apk-signature.txt", signature)
    return {
        "remote_path": remote,
        "size": local.stat().st_size,
        "sha256": hashlib.sha256(local.read_bytes()).hexdigest(),
        "certificate_sha256": apk_fingerprint(signature),
    }


def capture_ui(
    adb: str, serial: str, out_dir: Path, screenshot: bool, timeout: int
) -> Dict[str, Any]:
    """Capture the currently displayed UI hierarchy and optional screenshot."""
    remote_xml = "/sdcard/homepot-evidence-ui.xml"
    dump = run_adb(
        adb, serial, ["shell", "uiautomator", "dump", remote_xml], timeout=timeout
    )
    write_text(out_dir / "ui-dump.txt", render_result(dump))
    hierarchy = run_adb(adb, serial, ["exec-out", "cat", remote_xml], timeout=timeout)
    run_adb(adb, serial, ["shell", "rm", "-f", remote_xml], timeout=timeout)
    xml = redact(hierarchy.stdout)
    write_text(out_dir / "ui-hierarchy.xml", xml)
    texts: List[str] = []
    for value in re.findall(r'(?:text|content-desc)="([^"]+)"', xml):
        cleaned = value.strip()
        if cleaned and cleaned not in texts:
            texts.append(cleaned)
    write_text(out_dir / "ui-text.txt", "\n".join(texts))
    result: Dict[str, Any] = {
        "dump_ok": dump.ok,
        "texts": texts,
    }
    if screenshot:
        code, data, error = run_adb_bytes(
            adb, serial, ["exec-out", "screencap", "-p"], timeout=timeout
        )
        if code == 0 and data:
            (out_dir / "screenshot.png").write_bytes(data)
            result["screenshot"] = "screenshot.png"
        else:
            write_text(out_dir / "screenshot-error.txt", error)
            result["screenshot_error"] = error
    return result


def unique_output_dir(base: Path, phase: str) -> Path:
    """Create a timestamped directory without overwriting earlier evidence."""
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = base / f"{phase}-{stamp}"
    suffix = 2
    while candidate.exists():
        candidate = base / f"{phase}-{stamp}-{suffix}"
        suffix += 1
    candidate.mkdir(parents=True)
    return candidate


def git_commit() -> Optional[str]:
    """Return the current repository commit when running inside a checkout."""
    try:
        completed = subprocess.run(  # noqa: S603, S607
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return completed.stdout.strip() or None


def capture_snapshot(
    adb: str,
    serial: str,
    out_dir: Path,
    phase: str,
    options: CaptureOptions,
) -> Dict[str, Any]:
    """Capture all evidence files and return the summary dictionary."""
    out_dir.mkdir(parents=True, exist_ok=True)
    timeout = options.timeout
    props_result = run_adb(adb, serial, ["shell", "getprop"], timeout=timeout)
    write_text(out_dir / "device-properties.txt", render_result(props_result))
    props = parse_getprop(props_result.stdout)

    package_result = run_adb(
        adb, serial, ["shell", "dumpsys", "package", APP_ID], timeout=timeout
    )
    write_text(out_dir / "app-package.txt", render_result(package_result))
    package = parse_package(package_result.stdout)
    components = filter_lines(
        package_result.stdout,
        (
            re.compile(r"BootReceiver"),
            re.compile(r"HomepotAgentService"),
            re.compile(r"ApkInstallReceiver"),
            re.compile(r"ApkResultRetryService"),
            re.compile(r"AgentControlProvider"),
            re.compile(r"AgentStoreProvider"),
        ),
        context=2,
    )
    write_text(out_dir / "app-components.txt", components)

    pidof_result = run_adb(adb, serial, ["shell", "pidof", APP_ID], timeout=timeout)
    ps_result = run_adb(adb, serial, ["shell", "ps", "-A"], timeout=timeout)
    processes_result = run_adb(
        adb,
        serial,
        ["shell", "dumpsys", "activity", "processes"],
        timeout=timeout,
    )
    process_text = filter_lines(
        ps_result.stdout + processes_result.stdout,
        (re.compile(re.escape(APP_ID)),),
        context=0,
    )
    write_text(
        out_dir / "processes.txt",
        "\n\n".join(
            (
                render_result(pidof_result),
                "$ adb shell ps -A | grep com.homepot.agent\n"
                f"{process_text or 'no matching process'}",
            )
        ),
    )
    services_result = run_adb(
        adb,
        serial,
        ["shell", "dumpsys", "activity", "services", APP_ID],
        timeout=timeout,
    )
    service_detail = run_adb(
        adb,
        serial,
        ["shell", "dumpsys", "activity", "service", AGENT_SERVICE],
        timeout=timeout,
    )
    services_text = services_result.stdout + service_detail.stdout
    write_text(
        out_dir / "services.txt",
        "\n\n".join((render_result(services_result), render_result(service_detail))),
    )
    runtime = parse_runtime(pidof_result.stdout, process_text, services_text)

    notifications = run_adb(
        adb,
        serial,
        ["shell", "dumpsys", "notification", "--noredact"],
        timeout=timeout,
    )
    notification_text = filter_lines(
        notifications.stdout, (re.compile(re.escape(APP_ID)),), context=3
    )
    write_text(
        out_dir / "notifications.txt",
        "$ adb shell dumpsys notification --noredact | grep com.homepot.agent\n"
        f"{notification_text or 'no matching notification'}",
    )

    deviceidle = run_adb(
        adb, serial, ["shell", "dumpsys", "deviceidle"], timeout=timeout
    )
    whitelist = run_adb(
        adb,
        serial,
        ["shell", "dumpsys", "deviceidle", "whitelist"],
        timeout=timeout,
    )
    write_text(
        out_dir / "deviceidle.txt",
        "\n\n".join((render_result(deviceidle), render_result(whitelist))),
    )
    idle = parse_deviceidle(deviceidle.stdout)

    bucket = run_adb(
        adb,
        serial,
        ["shell", "am", "get-standby-bucket", APP_ID],
        timeout=timeout,
    )
    write_text(out_dir / "standby-bucket.txt", render_result(bucket))

    power = run_adb(adb, serial, ["shell", "dumpsys", "power"], timeout=timeout)
    battery = run_adb(adb, serial, ["shell", "dumpsys", "battery"], timeout=timeout)
    write_text(
        out_dir / "power.txt",
        "\n\n".join((render_result(power), render_result(battery))),
    )
    power_summary = parse_power(power.stdout)
    power_summary.update(parse_battery(battery.stdout))

    airplane = run_adb(
        adb,
        serial,
        ["shell", "settings", "get", "global", "airplane_mode_on"],
        timeout=timeout,
    )
    wifi = run_adb(
        adb,
        serial,
        ["shell", "settings", "get", "global", "wifi_on"],
        timeout=timeout,
    )
    mobile = run_adb(
        adb,
        serial,
        ["shell", "settings", "get", "global", "mobile_data"],
        timeout=timeout,
    )
    connectivity = run_adb(
        adb,
        serial,
        ["shell", "dumpsys", "connectivity"],
        timeout=timeout,
    )
    connectivity_filtered = filter_lines(
        connectivity.stdout,
        (
            re.compile(r"Active default network", re.IGNORECASE),
            re.compile(r"NetworkAgentInfo", re.IGNORECASE),
            re.compile(r"VALIDATED", re.IGNORECASE),
            re.compile(r"CONNECTED", re.IGNORECASE),
            re.compile(r"Transports", re.IGNORECASE),
        ),
        context=1,
    )
    write_text(
        out_dir / "network.txt",
        "\n\n".join(
            (
                render_result(airplane),
                render_result(wifi),
                render_result(mobile),
                "$ adb shell dumpsys connectivity (filtered)\n"
                f"{connectivity_filtered or 'no matching network lines'}",
            )
        ),
    )
    network_summary = parse_network(
        airplane.stdout, wifi.stdout, mobile.stdout, connectivity.stdout
    )

    boot_count = run_adb(
        adb,
        serial,
        ["shell", "settings", "get", "global", "boot_count"],
        timeout=timeout,
    )
    uptime = run_adb(adb, serial, ["shell", "cat", "/proc/uptime"], timeout=timeout)
    device_date = run_adb(adb, serial, ["shell", "date"], timeout=timeout)
    write_text(
        out_dir / "boot.txt",
        "\n\n".join(
            (
                render_result(boot_count),
                render_result(uptime),
                render_result(device_date),
            )
        ),
    )
    boot = parse_boot(boot_count.stdout, uptime.stdout)
    boot["sys_boot_completed"] = props.get("sys.boot_completed")
    boot["device_date"] = device_date.stdout.strip()

    logcat = run_adb(
        adb,
        serial,
        [
            "logcat",
            "-d",
            "-b",
            "main",
            "-b",
            "system",
            "-v",
            "threadtime",
            "-t",
            str(options.logcat_lines),
        ],
        timeout=max(timeout, 60),
    )
    filtered_log = filter_lines(logcat.stdout, LOG_PATTERNS, context=1)
    write_text(out_dir / "logcat-filtered.txt", redact(filtered_log))
    crash = run_adb(
        adb,
        serial,
        ["logcat", "-d", "-b", "crash", "-v", "threadtime"],
        timeout=max(timeout, 60),
    )
    write_text(
        out_dir / "logcat-crash.txt",
        redact(filter_lines(crash.stdout, (re.compile(r"."),), context=0)),
    )

    ui: Dict[str, Any] = {}
    if options.with_ui:
        ui = capture_ui(adb, serial, out_dir, options.screenshot, max(timeout, 60))

    installed_apk: Dict[str, Any] = {}
    if options.verify_signature:
        installed_apk = pull_installed_apk(adb, serial, out_dir, max(timeout, 60))

    candidate = candidate_apk_summary(options.candidate_apk)
    if candidate.get("signature_output"):
        write_text(
            out_dir / "candidate-apk-signature.txt",
            candidate["signature_output"],
        )

    metadata = (
        f"phase: {phase}\n"
        f"label: {options.label}\n"
        f"serial: {serial}\n"
        f"captured_at: {dt.datetime.now(dt.timezone.utc).isoformat()}\n"
        f"host: {socket.gethostname()}\n"
        f"platform: {platform.platform()}\n"
        f"repo_commit: {git_commit() or 'unknown'}\n"
        f"adb: {adb}\n"
    )
    write_text(out_dir / "metadata.txt", metadata)

    summary: Dict[str, Any] = {
        "phase": phase,
        "label": options.label,
        "serial": serial,
        "captured_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "repo_commit": git_commit(),
        "host": socket.gethostname(),
        "device": {
            "manufacturer": props.get("ro.product.manufacturer"),
            "brand": props.get("ro.product.brand"),
            "model": props.get("ro.product.model"),
            "android_release": props.get("ro.build.version.release"),
            "sdk": props.get("ro.build.version.sdk"),
            "security_patch": props.get("ro.build.version.security_patch"),
            "fingerprint": props.get("ro.build.fingerprint"),
            "build_type": props.get("ro.build.type"),
            "debuggable": props.get("ro.debuggable"),
            "abi": props.get("ro.product.cpu.abi"),
        },
        "app": package,
        "runtime": runtime,
        "network": network_summary,
        "power": power_summary,
        "deviceidle": idle,
        "standby_bucket": bucket.stdout.strip() or None,
        "boot": boot,
        "installed_apk": installed_apk,
        "candidate_apk": candidate,
        "ui": ui,
        "files": sorted(path.name for path in out_dir.iterdir()),
    }
    write_text(out_dir / "summary.json", json.dumps(summary, indent=2, sort_keys=True))
    write_summary_markdown(out_dir / "summary.md", summary)
    return summary


def format_value(value: Any) -> str:
    """Format a summary value for Markdown tables."""
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value) or "none"
    return str(value)


def write_summary_markdown(path: Path, summary: Dict[str, Any]) -> None:
    """Write the operator-facing evidence summary."""
    device = summary["device"]
    app = summary["app"]
    runtime = summary["runtime"]
    network = summary.get("network") or {}
    power = summary["power"]
    idle = summary["deviceidle"]
    boot = summary["boot"]
    candidate = summary.get("candidate_apk") or {}
    installed = summary.get("installed_apk") or {}
    ui = summary.get("ui") or {}

    lines = [
        f"# Android validation evidence: {summary['phase']}",
        "",
        f"- Captured: {summary['captured_at']}",
        f"- Serial: `{summary['serial']}`",
        f"- Host: `{summary['host']}`",
        f"- Repository commit: `{summary.get('repo_commit') or 'unknown'}`",
        f"- Phase checklist: {len(PHASE_CHECKS[summary['phase']])} items",
        "",
        "## Device",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Manufacturer | {format_value(device.get('manufacturer'))} |",
        f"| Model | {format_value(device.get('model'))} |",
        f"| Android release | {format_value(device.get('android_release'))} |",
        f"| SDK | {format_value(device.get('sdk'))} |",
        f"| Build type | {format_value(device.get('build_type'))} |",
        f"| Fingerprint | `{format_value(device.get('fingerprint'))}` |",
        f"| ABI | {format_value(device.get('abi'))} |",
        f"| Security patch | {format_value(device.get('security_patch'))} |",
        "",
        "## App and runtime",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Package | `{APP_ID}` |",
        f"| versionName | {format_value(app.get('version_name'))} |",
        f"| versionCode | {format_value(app.get('version_code'))} |",
        f"| Debuggable | {format_value(app.get('debuggable'))} |",
        f"| First install | {format_value(app.get('first_install_time'))} |",
        f"| Last update | {format_value(app.get('last_update_time'))} |",
        f"| Main process PID | {format_value(runtime.get('pids'))} |",
        f"| :agent process | {format_value(runtime.get('agent_process_present'))} |",
        f"| Foreground service | {format_value(runtime.get('service_running'))} |",
        f"| Service foreground | {format_value(runtime.get('service_foreground'))} |",
        "",
        "## Power and boot",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Boot count | {format_value(boot.get('boot_count'))} |",
        f"| Uptime seconds | {format_value(boot.get('uptime_seconds'))} |",
        f"| sys.boot_completed | {format_value(boot.get('sys_boot_completed'))} |",
        f"| Doze state | {format_value(idle.get('state'))} |",
        f"| Doze light state | {format_value(idle.get('light_state'))} |",
        f"| Screen on | {format_value(idle.get('screen_on'))} |",
        f"| Charging | {format_value(idle.get('charging'))} |",
        f"| Standby bucket | {format_value(summary.get('standby_bucket'))} |",
        f"| Wakefulness | {format_value(power.get('wakefulness'))} |",
        f"| Battery level | {format_value(power.get('level'))} |",
        f"| Battery powered | {format_value(power.get('powered'))} |",
        f"| Airplane mode | {format_value(network.get('airplane_mode'))} |",
        f"| Wi-Fi setting | {format_value(network.get('wifi_enabled'))} |",
        f"| Mobile data setting | {format_value(network.get('mobile_data'))} |",
        "| Active default network | "
        f"{format_value(network.get('active_default_network'))} |",
        "",
    ]
    if candidate:
        lines.extend(
            [
                "## Candidate APK",
                "",
                "| Field | Value |",
                "|---|---|",
                f"| Path | `{format_value(candidate.get('path'))}` |",
                f"| Size | {format_value(candidate.get('size'))} |",
                f"| SHA-256 | `{format_value(candidate.get('sha256'))}` |",
                "| Certificate SHA-256 | "
                f"`{format_value(candidate.get('certificate_sha256'))}` |",
                "",
            ]
        )
    if installed:
        lines.extend(
            [
                "## Installed APK",
                "",
                "| Field | Value |",
                "|---|---|",
                f"| Remote path | `{format_value(installed.get('remote_path'))}` |",
                f"| SHA-256 | `{format_value(installed.get('sha256'))}` |",
                "| Certificate SHA-256 | "
                f"`{format_value(installed.get('certificate_sha256'))}` |",
                "",
            ]
        )
    if ui:
        texts = ui.get("texts") or []
        lines.extend(
            [
                "## UI evidence",
                "",
                f"- UI dump succeeded: {format_value(ui.get('dump_ok'))}",
                f"- Screenshot: {format_value(ui.get('screenshot'))}",
                "",
                "Captured UI text:",
                "",
            ]
        )
        lines.extend(f"- {text}" for text in texts)
        if not texts:
            lines.append("- none")
        lines.append("")

    lines.extend(
        [
            "## Evidence files",
            "",
            "| File | Contents |",
            "|---|---|",
            "| `metadata.txt` | Capture time, host, serial, phase, commit |",
            "| `device-properties.txt` | Full `getprop` output |",
            "| `app-package.txt` | Full package dump for the app |",
            "| `app-components.txt` | Service, receiver, and provider entries |",
            "| `processes.txt` | `pidof`, `ps -A`, and activity process state |",
            "| `services.txt` | Activity service records for the app |",
            "| `notifications.txt` | App notification records |",
            "| `deviceidle.txt` | Doze state and whitelist |",
            "| `standby-bucket.txt` | App standby bucket |",
            "| `power.txt` | Power and battery dumps |",
            "| `network.txt` | Airplane mode, Wi-Fi/mobile settings, and connectivity summary |",
            "| `boot.txt` | Boot count, uptime, and device date |",
            "| `logcat-filtered.txt` | Agent, Python, FCM, and installer log lines |",
            "| `logcat-crash.txt` | Crash buffer |",
            "| `ui-hierarchy.xml`, `ui-text.txt`, `screenshot.png` | Optional UI evidence |",
            "| `installed-apk-signature.txt` | Optional installed APK certificate |",
            "| `summary.json` | Machine-readable snapshot |",
            "",
            "## Phase checklist",
            "",
        ]
    )
    lines.extend(f"- [ ] {item}" for item in PHASE_CHECKS[summary["phase"]])
    lines.extend(
        [
            "",
            "## Review notes",
            "",
            "- Confirm heartbeat, telemetry, and command delivery in the Dashboard; "
            "this snapshot only proves on-device state.",
            "- Review logcat, UI text, and screenshots for device identifiers or "
            "credentials before attaching them to a shared report.",
            "- Keep the raw evidence directory with the filled device test report "
            "so each claim is reproducible.",
            "",
        ]
    )
    write_text(path, "\n".join(lines))


def flatten_summary(summary: Dict[str, Any]) -> Dict[str, str]:
    """Flatten selected summary fields for comparison."""
    selected = {
        "app.version_name": summary.get("app", {}).get("version_name"),
        "app.version_code": summary.get("app", {}).get("version_code"),
        "app.debuggable": summary.get("app", {}).get("debuggable"),
        "app.first_install_time": summary.get("app", {}).get("first_install_time"),
        "app.last_update_time": summary.get("app", {}).get("last_update_time"),
        "runtime.pids": summary.get("runtime", {}).get("pids"),
        "runtime.agent_process_present": summary.get("runtime", {}).get(
            "agent_process_present"
        ),
        "runtime.service_running": summary.get("runtime", {}).get("service_running"),
        "runtime.service_foreground": summary.get("runtime", {}).get(
            "service_foreground"
        ),
        "boot.boot_count": summary.get("boot", {}).get("boot_count"),
        "boot.uptime_seconds": summary.get("boot", {}).get("uptime_seconds"),
        "boot.sys_boot_completed": summary.get("boot", {}).get("sys_boot_completed"),
        "deviceidle.state": summary.get("deviceidle", {}).get("state"),
        "deviceidle.light_state": summary.get("deviceidle", {}).get("light_state"),
        "standby_bucket": summary.get("standby_bucket"),
        "power.wakefulness": summary.get("power", {}).get("wakefulness"),
        "power.level": summary.get("power", {}).get("level"),
        "power.powered": summary.get("power", {}).get("powered"),
        "network.airplane_mode": summary.get("network", {}).get("airplane_mode"),
        "network.wifi_enabled": summary.get("network", {}).get("wifi_enabled"),
        "network.mobile_data": summary.get("network", {}).get("mobile_data"),
        "network.active_default_network": summary.get("network", {}).get(
            "active_default_network"
        ),
    }
    return {key: format_value(value) for key, value in selected.items()}


def compare_summaries(previous: Dict[str, Any], current: Dict[str, Any]) -> str:
    """Return a Markdown comparison of two snapshots."""
    before = flatten_summary(previous)
    after = flatten_summary(current)
    rows = []
    changed = 0
    for key in before:
        old = before[key]
        new = after.get(key, "unknown")
        is_changed = old != new
        changed += int(is_changed)
        marker = "yes" if is_changed else "no"
        rows.append(f"| `{key}` | {old} | {new} | {marker} |")
    lines = [
        "# Android evidence comparison",
        "",
        f"- Previous: {previous.get('captured_at')} "
        f"({previous.get('phase')}, serial {previous.get('serial')})",
        f"- Current: {current.get('captured_at')} "
        f"({current.get('phase')}, serial {current.get('serial')})",
        f"- Changed fields: {changed}",
        "",
        "| Field | Previous | Current | Changed |",
        "|---|---|---|---|",
    ]
    lines.extend(rows)
    lines.extend(
        [
            "",
            "## Interpretation",
            "",
            "- For a reboot check, expect `boot.boot_count` to increase, "
            "`boot.uptime_seconds` to reset, and the agent process to return.",
            "- For an update check, expect `app.version_name`, "
            "`app.version_code`, and `app.last_update_time` to change while the "
            "certificate digest stays stable.",
            "- A changed PID alone is normal after a restart; correlate it with "
            "the service and heartbeat evidence.",
            "- For a resilience network check, expect `network.airplane_mode`, "
            "`network.wifi_enabled`, `network.mobile_data`, or "
            "`network.active_default_network` to change when connectivity is "
            "removed and restored.",
            "",
        ]
    )
    return "\n".join(lines)


def resolve_summary(path: Path) -> Path:
    """Accept a snapshot directory or a summary.json path."""
    if path.is_dir():
        path = path / "summary.json"
    if not path.is_file():
        raise EvidenceError(f"Previous snapshot summary not found: {path}")
    return path


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Collect read-only Android device evidence for HOMEPOT validation. "
            "See docs/android-device-validation.md for the full runbook."
        )
    )
    parser.add_argument(
        "--phase",
        choices=PHASES,
        default="baseline",
        help="Validation phase that determines the checklist (default: baseline)",
    )
    parser.add_argument(
        "--serial",
        help="adb device serial; required when more than one device is connected",
    )
    parser.add_argument(
        "--label",
        default="device",
        help="Short label stored in the summary (default: device)",
    )
    parser.add_argument(
        "--out",
        default="soak-runs/android-evidence",
        help="Directory that receives timestamped snapshots",
    )
    parser.add_argument(
        "--previous",
        help="Earlier snapshot directory or summary.json to compare against",
    )
    parser.add_argument(
        "--apk",
        help="Optional candidate APK to hash and inspect without installing",
    )
    parser.add_argument(
        "--with-ui",
        action="store_true",
        help=(
            "Capture the currently displayed UI hierarchy and screenshot "
            "without launching the app"
        ),
    )
    parser.add_argument(
        "--no-screenshot",
        action="store_true",
        help="Skip the screenshot when --with-ui is used",
    )
    parser.add_argument(
        "--verify-signature",
        action="store_true",
        help="Pull the installed base APK and print its signing certificate",
    )
    parser.add_argument(
        "--logcat-lines",
        type=int,
        default=DEFAULT_LOG_LINES,
        help=f"Recent logcat lines to inspect (default: {DEFAULT_LOG_LINES})",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Per-command adb timeout in seconds (default: 30)",
    )
    parser.add_argument(
        "--adb",
        default=os.environ.get("ADB", "adb"),
        help="adb executable (default: $ADB or adb)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the collector and print the generated paths."""
    parser = build_parser()
    args = parser.parse_args(argv)
    adb = args.adb
    try:
        serial = select_serial(adb, args.serial)
        out_dir = unique_output_dir(Path(args.out).expanduser(), args.phase)
        options = CaptureOptions(
            label=args.label,
            with_ui=args.with_ui,
            screenshot=not args.no_screenshot,
            verify_signature=args.verify_signature,
            candidate_apk=Path(args.apk).expanduser() if args.apk else None,
            logcat_lines=max(1, args.logcat_lines),
            timeout=max(1, args.timeout),
        )
        summary = capture_snapshot(adb, serial, out_dir, args.phase, options)
        print(f"Evidence: {out_dir}")
        print(f"Summary:  {out_dir / 'summary.md'}")
        if args.previous:
            previous_path = resolve_summary(Path(args.previous).expanduser())
            previous = json.loads(previous_path.read_text(encoding="utf-8"))
            comparison = compare_summaries(previous, summary)
            comparison_path = out_dir / "comparison.md"
            write_text(comparison_path, comparison)
            print(f"Compared: {comparison_path}")
        return 0
    except EvidenceError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
