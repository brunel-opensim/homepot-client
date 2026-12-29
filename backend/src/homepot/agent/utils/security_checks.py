"""Non-elevated security-posture collectors for the real device agent.

The collectors are intentionally best-effort. A missing tool, an unsupported
platform, or a permission failure degrades the affected signal to ``unknown``
(or ``None`` for numeric values) instead of raising, so the telemetry loop can
always ship a payload. See ``docs/anomaly-detection.md`` for the signal model.

Antivirus, definitions age, active-threat counts, the firewall state, the OS
security-update age, and the agent's own file digest are collected here. The
server compares that digest against a per-device baseline (trust on first use)
and derives the ``match``/``mismatch`` verdict.
"""

from datetime import datetime, timezone
import gzip
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess  # noqa: S404 - fixed argv, no shell
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_COMMAND_TIMEOUT_SECONDS = 15.0

# XProtect resources updated when Apple ships new macOS malware definitions.
# Used as a fallback when the pkgutil receipts are unavailable.
_MACOS_XPROTECT_DEFINITION_PATHS: Tuple[Path, ...] = (
    Path(
        "/Library/Apple/System/Library/CoreServices/XProtect.bundle/"
        "Contents/Resources/XProtect.meta.plist"
    ),
    Path(
        "/Library/Apple/System/Library/CoreServices/XProtect.bundle/"
        "Contents/Resources/XProtect.plist"
    ),
    Path(
        "/Library/Apple/System/Library/CoreServices/XProtect.bundle/"
        "Contents/Resources/XProtect.yara"
    ),
)

# Linux antivirus engines we recognise. The tuple is ordered so a host running
# more than one engine reports the most common one first.
_LINUX_AV_COMMANDS: Dict[str, Tuple[str, ...]] = {
    "clamav": ("clamdscan", "clamscan"),
    "mdatp": ("mdatp",),
    "sophos": ("savscan",),
    "crowdstrike": ("falconctl",),
    "sentinelone": ("sentinelctl",),
}

_CLAMAV_DEFINITION_DIR = Path("/var/lib/clamav")
_CLAMAV_DEFINITION_PATTERNS = ("*.cvd", "*.cld")

_WINDOWS_STATUS_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$s=Get-MpComputerStatus;"
    "$av=@(Get-CimInstance -Namespace root/SecurityCenter2 "
    "-ClassName AntiVirusProduct -ErrorAction SilentlyContinue);"
    "[pscustomobject]@{"
    "defender_enabled=$s.AntivirusEnabled;"
    "real_time_protection=$s.RealTimeProtectionEnabled;"
    "definitions_age_days=$s.AntivirusSignatureAge;"
    "registered_av_count=$av.Count"
    "}|ConvertTo-Json -Compress"
)

_WINDOWS_THREAT_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$t=@(Get-MpThreat -ErrorAction SilentlyContinue);"
    "if (Get-Command Get-MpThreat -ErrorAction SilentlyContinue) "
    "{ $t.Count } else { $null }"
)

# v1 surfaces the Public profile only; Domain and Private are not reported.
# ``Enabled`` is a GpoBoolean: coerce via ``.ToString() -eq 'True'`` so
# ConvertTo-Json emits a real JSON boolean rather than a "True" string.
_WINDOWS_FIREWALL_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$p=Get-NetFirewallProfile -Profile Public -ErrorAction SilentlyContinue;"
    "if ($p) { [pscustomobject]@{enabled=($p.Enabled.ToString() -eq 'True')}"
    "|ConvertTo-Json -Compress }"
)

# Linux firewall backends we recognise. The first installed backend whose unit
# is active marks the host as protected.
_LINUX_FIREWALL_UNITS: Tuple[Tuple[str, str], ...] = (
    ("ufw", "ufw"),
    ("firewall-cmd", "firewalld"),
)

# Newest installed Windows hotfix. ``Get-HotFix`` returns Win32_QuickFixEngineering
# entries with an ``InstalledOn`` date and works without elevation.
_WINDOWS_UPDATE_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$u=Get-HotFix | Where-Object { $_.InstalledOn } |"
    "Sort-Object InstalledOn -Descending | Select-Object -First 1;"
    "if ($u) {"
    " $u.InstalledOn.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')"
    "}"
)

# Package-manager logs used to approximate the last OS update on Linux. The
# parsers below look for the newest timestamp each backend records; if none is
# parseable, the newest log mtime is used as a coarse fallback.
_APT_HISTORY_LOGS: Tuple[Path, ...] = (
    Path("/var/log/apt/history.log"),
    Path("/var/log/apt/history.log.1.gz"),
)
_DPKG_LOG = Path("/var/log/dpkg.log")
_PACMAN_LOG = Path("/var/log/pacman.log")
_DNF_LOG = Path("/var/log/dnf.log")

_APT_END_DATE_RE = re.compile(r"^End-Date:\s*(.+)$", re.MULTILINE)
_LEADING_TIMESTAMP_RE = re.compile(
    r"^\[?(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[+-]\d{4})?)\]?",
    re.MULTILINE,
)

# Only the tail of a package-manager log is read; the newest entries live there.
_OS_UPDATE_LOG_TAIL_BYTES = 256 * 1024

# Agent files covered by the self-integrity digest. In a PyInstaller build the
# Python modules live inside the executable, so the digest covers the binary;
# from source it covers the agent package files plus the bundled config.
_AGENT_PACKAGE_DIR = Path(__file__).resolve().parent.parent
_AGENT_CONFIG_FILE = _AGENT_PACKAGE_DIR / "agent-config.json"
_INTEGRITY_CHUNK_BYTES = 1024 * 1024


def _unknown_posture() -> Dict[str, Any]:
    """Return the all-unknown security posture."""
    return {
        "av_status": "unknown",
        "av_real_time_protection": "unknown",
        "av_definitions_age_days": None,
        "active_threat_count": None,
    }


def _run(argv: List[str], *, accept_nonzero: bool = False) -> Optional[str]:
    """Run a read-only command and return stripped stdout, or ``None``.

    ``systemctl is-active`` uses its exit code to communicate state, so callers
    that need the textual answer pass ``accept_nonzero=True``.
    """
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=_COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("Security command failed (%s): %s", argv[0], exc)
        return None
    if completed.returncode != 0 and not accept_nonzero:
        logger.debug(
            "Security command exited %s (%s): %s",
            completed.returncode,
            argv[0],
            (completed.stderr or "").strip(),
        )
        return None
    return (completed.stdout or "").strip()


def _as_int(value: Any) -> Optional[int]:
    """Convert a non-negative numeric value to ``int``, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0:
        return None
    return int(value)


def _yes_no(value: Any) -> str:
    """Map a boolean-like value to ``yes``/``no``/``unknown``.

    Accepts Python booleans and the common string forms, so a PowerShell
    ``ConvertTo-Json`` that emits a string (the ``GpoBoolean`` quirk in
    Windows PowerShell 5.1) still maps correctly.
    """
    if value is True or (
        isinstance(value, str) and value.strip().lower() in ("true", "yes", "1", "on")
    ):
        return "yes"
    if value is False or (
        isinstance(value, str) and value.strip().lower() in ("false", "no", "0", "off")
    ):
        return "no"
    return "unknown"


def _collect_windows() -> Dict[str, Any]:
    """Collect Defender/registered-AV status, definitions age, and threats."""
    posture = _unknown_posture()
    raw = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WINDOWS_STATUS_SCRIPT,
        ]
    )
    if not raw:
        return posture

    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.debug("Unparseable Windows security status: %s", raw)
        return posture
    if not isinstance(data, dict):
        return posture

    defender_enabled = data.get("defender_enabled")
    registered_count = _as_int(data.get("registered_av_count"))

    # A registered third-party antivirus in Security Center takes precedence
    # over a disabled Defender: the device is still protected.
    if defender_enabled is True:
        posture["av_status"] = "yes"
        posture["av_real_time_protection"] = _yes_no(data.get("real_time_protection"))
        posture["av_definitions_age_days"] = _as_int(data.get("definitions_age_days"))
    elif registered_count:
        posture["av_status"] = "yes"
    elif defender_enabled is False:
        posture["av_status"] = "no"
    else:
        # Neither Defender nor Security Center had anything to report. Do not
        # claim "no antivirus" when the query itself may simply be unavailable.
        posture["av_status"] = "unknown"

    if defender_enabled is True:
        raw_count = _run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                _WINDOWS_THREAT_SCRIPT,
            ]
        )
        if raw_count is not None:
            try:
                posture["active_threat_count"] = max(0, int(raw_count))
            except ValueError:
                logger.debug("Unparseable Windows threat count: %s", raw_count)

    return posture


def _collect_macos_av_definitions_age() -> Optional[int]:
    """Return days since the newest XProtect definition payload install.

    Prefers the ``pkgutil`` receipt install-time for any XProtect package
    (``XProtectPlistConfigData``/``XProtectPayloads``), falling back to the
    newest XProtect resource file mtime when receipts are unavailable.
    """
    newest: Optional[float] = None
    packages = _run(["pkgutil", "--pkgs"])
    if packages:
        for package in (line.strip() for line in packages.splitlines() if line.strip()):
            if "xprotect" not in package.lower():
                continue
            info = _run(["pkgutil", "--pkg-info", package])
            if not info:
                continue
            match = re.search(r"install-time:\s*(\d+)", info)
            if match:
                try:
                    stamp = float(match.group(1))
                except ValueError:
                    continue
                if newest is None or stamp > newest:
                    newest = stamp
    if newest is None:
        for path in _MACOS_XPROTECT_DEFINITION_PATHS:
            try:
                stamp = path.stat().st_mtime
            except OSError:
                continue
            if newest is None or stamp > newest:
                newest = stamp
    if newest is None:
        return None
    return int(max(0.0, time.time() - newest) // 86400)


def _collect_macos() -> Dict[str, Any]:
    """Report macOS XProtect status, daemon state, and definitions age.

    XProtect ships with macOS and cannot be disabled like a standalone AV, so
    ``av_status`` is ``yes``. Real-time protection is inferred from the
    ``xprotectd`` daemon actually running; Apple does not expose an active
    threat count through a supported non-interactive API, so that stays
    unknown unless a future collector adds a detection-log source.
    """
    posture = _unknown_posture()
    # XProtect ships with macOS and cannot be disabled like a standalone AV.
    posture["av_status"] = "yes"
    daemon = _run(["pgrep", "-x", "xprotectd"])
    if daemon is not None and daemon.strip():
        posture["av_real_time_protection"] = "yes"
    posture["av_definitions_age_days"] = _collect_macos_av_definitions_age()
    return posture


def _detect_linux_engine() -> Optional[str]:
    """Return the first recognised Linux antivirus engine, or ``None``."""
    for engine, commands in _LINUX_AV_COMMANDS.items():
        if any(shutil.which(command) for command in commands):
            return engine
    return None


def _definitions_age_days(directory: Path, patterns: Tuple[str, ...]) -> Optional[int]:
    """Return the age in whole days of the newest definition file, or ``None``."""
    newest: Optional[float] = None
    for pattern in patterns:
        try:
            paths = list(directory.glob(pattern))
        except OSError:
            continue
        for path in paths:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if newest is None or mtime > newest:
                newest = mtime
    if newest is None:
        return None
    age_seconds = max(0.0, time.time() - newest)
    return int(age_seconds // 86400)


def _collect_clamav() -> Dict[str, Any]:
    """Collect ClamAV daemon state and signature-database age."""
    posture = _unknown_posture()
    posture["av_definitions_age_days"] = _definitions_age_days(
        _CLAMAV_DEFINITION_DIR, _CLAMAV_DEFINITION_PATTERNS
    )

    status = _run(["systemctl", "is-active", "clamav-daemon"], accept_nonzero=True)
    if status is None:
        status = _run(["systemctl", "is-active", "clamd"], accept_nonzero=True)

    if status == "active":
        posture["av_status"] = "yes"
        posture["av_real_time_protection"] = "yes"
    elif status in {"inactive", "failed", "deactivating"}:
        posture["av_status"] = "no"
        posture["av_real_time_protection"] = "no"
    elif shutil.which("clamdscan") is None:
        # An on-demand ``clamscan``-only install is installed but not real-time.
        posture["av_status"] = "yes"
        posture["av_real_time_protection"] = "no"
    else:
        # The daemon package is installed but its state could not be read.
        posture["av_status"] = "yes"
        posture["av_real_time_protection"] = "unknown"

    return posture


def _collect_mdatp() -> Dict[str, Any]:
    """Collect Microsoft Defender for Endpoint state on Linux."""
    posture = _unknown_posture()

    real_time = _run(["mdatp", "health", "--field", "real_time_protection_enabled"])
    if real_time is not None:
        normalized = real_time.lower()
        if normalized == "true":
            posture["av_status"] = "yes"
            posture["av_real_time_protection"] = "yes"
        elif normalized == "false":
            posture["av_status"] = "no"
            posture["av_real_time_protection"] = "no"

    minutes_raw = _run(
        ["mdatp", "health", "--field", "definitions_updated_minutes_ago"]
    )
    if minutes_raw is not None:
        try:
            minutes = max(0, int(float(minutes_raw)))
        except ValueError:
            minutes = 0
        posture["av_definitions_age_days"] = minutes // (24 * 60)

    return posture


def _collect_linux() -> Dict[str, Any]:
    """Collect Linux antivirus signals for recognised engines."""
    engine = _detect_linux_engine()
    if engine is None:
        posture = _unknown_posture()
        posture["av_status"] = "none"
        return posture
    if engine == "clamav":
        return _collect_clamav()
    if engine == "mdatp":
        return _collect_mdatp()

    # A recognised engine is installed, but we cannot verify whether it is
    # enabled without engine-specific commands.
    posture = _unknown_posture()
    posture["av_status"] = "unknown"
    return posture


def _service_state_to_yes_no(state: Optional[str]) -> str:
    """Map ``systemctl is-active`` output to ``yes``/``no``/``unknown``."""
    if state == "active":
        return "yes"
    if state in {"inactive", "failed", "deactivating"}:
        return "no"
    return "unknown"


def _collect_windows_firewall() -> str:
    """Return the Windows Public-profile firewall state."""
    raw = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WINDOWS_FIREWALL_SCRIPT,
        ]
    )
    if not raw:
        logger.debug("Windows firewall query returned no output")
        return "unknown"
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.debug("Unparseable Windows firewall status: %s", raw)
        return "unknown"
    if not isinstance(data, dict):
        return "unknown"
    return _yes_no(data.get("enabled"))


def _collect_macos_firewall() -> str:
    """Return the macOS application-firewall state, non-elevated."""
    for command in (
        "/usr/libexec/ApplicationFirewall/socketfilterfw",
        "socketfilterfw",
    ):
        raw = _run([command, "--getglobalstate"])
        if raw is None:
            continue
        lowered = raw.lower()
        if "state = 1" in lowered:
            return "yes"
        if "state = 0" in lowered:
            return "no"
        if "enabled" in lowered:
            return "yes"
        if "disabled" in lowered:
            return "no"
        return "unknown"
    return "unknown"


def _collect_linux_firewall() -> str:
    """Return the Linux firewall state from ufw or firewalld, non-elevated."""
    states: List[Optional[str]] = []
    for command, unit in _LINUX_FIREWALL_UNITS:
        if shutil.which(command) is None:
            continue
        states.append(_run(["systemctl", "is-active", unit], accept_nonzero=True))
    if "active" in states:
        return "yes"
    if states and all(_service_state_to_yes_no(state) == "no" for state in states):
        return "no"
    return "unknown"


def _collect_firewall(system: str) -> str:
    """Return the firewall state for ``system``: yes, no, or unknown."""
    if system == "windows":
        return _collect_windows_firewall()
    if system == "darwin":
        return _collect_macos_firewall()
    if system == "linux":
        return _collect_linux_firewall()
    return "unknown"


def _parse_datetime(value: str) -> Optional[datetime]:
    """Parse a timestamp emitted by an OS update tool, or ``None``."""
    text = re.sub(r"\s+", " ", value.strip())
    if not text:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S %z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _days_since(moment: datetime) -> Optional[int]:
    """Return the whole-day age of ``moment`` relative to now, or ``None``."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    delta = datetime.now(timezone.utc) - moment
    return max(0, int(delta.total_seconds() // 86400))


def _read_log_tail(
    path: Path, max_bytes: int = _OS_UPDATE_LOG_TAIL_BYTES
) -> Optional[str]:
    """Return the tail of a (possibly gzipped) log file, or ``None``."""
    try:
        if not path.is_file():
            return None
        if path.suffix == ".gz":
            with gzip.open(path, "rt", errors="replace") as handle:
                return handle.read()
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            if size > max_bytes:
                handle.seek(size - max_bytes)
                data = handle.read()
                newline = data.find(b"\n")
                if newline != -1:
                    data = data[newline + 1 :]
            else:
                handle.seek(0)
                data = handle.read()
        return data.decode("utf-8", errors="replace")
    except OSError:
        return None


def _latest_timestamp(text: str, pattern: "re.Pattern[str]") -> Optional[datetime]:
    """Return the newest timestamp matched by ``pattern`` in ``text``."""
    for match in reversed(pattern.findall(text)):
        parsed = _parse_datetime(match)
        if parsed is not None:
            return parsed
    return None


def _linux_last_update_datetime() -> Optional[datetime]:
    """Return the newest package-manager update timestamp, or ``None``."""
    candidates: List[datetime] = []
    for log in _APT_HISTORY_LOGS:
        text = _read_log_tail(log)
        if text:
            found = _latest_timestamp(text, _APT_END_DATE_RE)
            if found is not None:
                candidates.append(found)
    for log in (_DPKG_LOG, _PACMAN_LOG, _DNF_LOG):
        text = _read_log_tail(log)
        if text:
            found = _latest_timestamp(text, _LEADING_TIMESTAMP_RE)
            if found is not None:
                candidates.append(found)
    if candidates:
        return max(candidates)

    # No parseable entry: fall back to the newest log modification time. This is
    # coarse but still reflects the last package-manager write.
    mtimes: List[float] = []
    for log in (*_APT_HISTORY_LOGS, _DPKG_LOG, _PACMAN_LOG, _DNF_LOG):
        try:
            mtimes.append(log.stat().st_mtime)
        except OSError:
            continue
    if not mtimes:
        return None
    return datetime.fromtimestamp(max(mtimes), tz=timezone.utc)


def _collect_windows_update_age() -> Optional[int]:
    """Return the age in days of the newest installed Windows hotfix."""
    raw = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WINDOWS_UPDATE_SCRIPT,
        ]
    )
    if not raw:
        return None
    parsed = _parse_datetime(raw)
    if parsed is None:
        logger.debug("Unparseable Windows update date: %s", raw)
        return None
    return _days_since(parsed)


def _collect_macos_update_age() -> Optional[int]:
    """Return the age in days of the newest macOS OS/security install."""
    raw = _run(["system_profiler", "SPInstallHistoryDataType", "-json"])
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.debug("Unparseable macOS install history")
        return None
    entries = data.get("SPInstallHistoryDataType") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return None

    latest: Optional[datetime] = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("_name", "")).lower()
        # Ignore app installs; keep OS releases and security updates.
        if "macos" not in name and "security" not in name:
            continue
        # ``system_profiler`` uses ``install_date``; accept ``installDate`` too.
        raw_date = entry.get("install_date") or entry.get("installDate") or ""
        parsed = _parse_datetime(str(raw_date))
        if parsed is not None and (latest is None or parsed > latest):
            latest = parsed
    if latest is None:
        return None
    return _days_since(latest)


def _collect_linux_update_age() -> Optional[int]:
    """Return the age in days of the newest Linux package-manager update."""
    moment = _linux_last_update_datetime()
    if moment is None:
        return None
    return _days_since(moment)


def _collect_os_update_age(system: str) -> Optional[int]:
    """Return the OS security-update age in days, or ``None`` if unknown."""
    if system == "windows":
        return _collect_windows_update_age()
    if system == "darwin":
        return _collect_macos_update_age()
    if system == "linux":
        return _collect_linux_update_age()
    return None


def _hash_file(path: Path) -> Optional[str]:
    """Return the SHA-256 hex digest of ``path``, or ``None`` on failure."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(_INTEGRITY_CHUNK_BYTES), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _source_agent_files() -> List[Path]:
    """Return the agent source files covered by the integrity digest."""
    try:
        files = [
            path
            for path in _AGENT_PACKAGE_DIR.rglob("*.py")
            if "__pycache__" not in path.parts
        ]
    except OSError:
        return []
    if _AGENT_CONFIG_FILE.is_file():
        files.append(_AGENT_CONFIG_FILE)
    return sorted(
        files, key=lambda path: path.relative_to(_AGENT_PACKAGE_DIR).as_posix()
    )


def _integrity_result(
    digest: Optional[str], scope: Optional[str], file_count: Optional[int]
) -> Dict[str, Any]:
    """Build the integrity posture fields with consistent ``None`` fallbacks."""
    return {
        "agent_file_integrity_digest": digest,
        "agent_file_integrity_scope": scope,
        "agent_file_integrity_file_count": file_count,
    }


def _collect_agent_integrity() -> Dict[str, Any]:
    """Return a digest over the agent's own files for server-side comparison."""
    if getattr(sys, "frozen", False):
        executable = getattr(sys, "executable", None)
        if not executable:
            return _integrity_result(None, "frozen", None)
        digest = _hash_file(Path(executable))
        return _integrity_result(digest, "frozen", 1 if digest else None)

    files = _source_agent_files()
    if not files:
        return _integrity_result(None, "source", None)
    lines: List[str] = []
    for path in files:
        digest = _hash_file(path)
        if digest is None:
            return _integrity_result(None, "source", None)
        relative = path.relative_to(_AGENT_PACKAGE_DIR).as_posix()
        lines.append(f"{relative}:{digest}")
    aggregate = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    return _integrity_result(aggregate, "source", len(files))


# Windows BitLocker volumes and Secure Boot state. ``Get-BitLockerVolume`` is
# best-effort and may require elevation; a failure degrades the affected signal
# to ``unknown`` instead of raising. Secure Boot reads the firmware-enable
# registry value rather than Confirm-SecureBootUEFI (which can throw).
_WINDOWS_DISK_ENCRYPTION_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$vols=@(Get-BitLockerVolume -ErrorAction SilentlyContinue);"
    "$on=0; $off=0; $unknown=0;"
    "foreach ($v in $vols) {"
    "if ($v.ProtectionStatus -eq 'On') { $on++ }"
    "elseif ($v.ProtectionStatus -eq 'Off') { $off++ }"
    "else { $unknown++ } }"
    "[pscustomobject]@{on=$on;off=$off;unknown=$unknown}|ConvertTo-Json -Compress"
)
# Secure Boot state is read from the firmware-enable registry value, which is
# reliable non-elevated; Confirm-SecureBootUEFI can throw (e.g. "not supported")
# and produced empty output on some hosts.
_WINDOWS_SECURE_BOOT_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$v=(Get-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Control"
    "\\SecureBoot\\State' -Name UEFISecureBootEnabled"
    " -ErrorAction SilentlyContinue).UEFISecureBootEnabled;"
    "if ($null -ne $v) { [pscustomobject]@{enabled=([int]$v -eq 1)}"
    "|ConvertTo-Json -Compress }"
)


def _collect_windows_secure_boot() -> str:
    """Return the Windows Secure Boot state: yes, no, or unknown."""
    raw = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WINDOWS_SECURE_BOOT_SCRIPT,
        ]
    )
    if not raw:
        logger.debug("Windows Secure Boot query returned no output")
        return "unknown"
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.debug("Unparseable Windows Secure Boot status: %s", raw)
        return "unknown"
    if not isinstance(data, dict):
        return "unknown"
    return _yes_no(data.get("enabled"))


def _disk_encryption_from_counts(data: Any) -> str:
    """Map BitLocker on/off/unknown counts to yes/no/partial/unknown."""
    if not isinstance(data, dict):
        return "unknown"
    on = _as_int(data.get("on")) or 0
    off = _as_int(data.get("off")) or 0
    unknown = _as_int(data.get("unknown")) or 0
    total = on + off + unknown
    if total == 0:
        return "unknown"
    # Any unreadable volume means we cannot assert the host is fully encrypted,
    # so degrade to unknown rather than mislabelling a protected host "no".
    if unknown > 0:
        return "unknown"
    if on == total:
        return "yes"
    if off == total:
        return "no"
    return "partial"


def _collect_windows_disk_encryption() -> str:
    """Return the Windows BitLocker state, falling back to elevation.

    ``Get-BitLockerVolume`` requires elevation, so a non-elevated run usually
    returns nothing; retry through the fixed elevated ``posture`` op so a real
    value is returned when the elevation task is set up.
    """
    raw = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WINDOWS_DISK_ENCRYPTION_SCRIPT,
        ]
    )
    if raw:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            logger.debug("Unparseable Windows disk-encryption status: %s", raw)
            data = None
        result = _disk_encryption_from_counts(data)
        if result != "unknown":
            return result

    try:
        from homepot.agent.utils.elevation import collect_posture

        posture = collect_posture()
    except Exception as exc:  # noqa: BLE001 - never break posture collection
        logger.debug("Elevated posture collection failed: %s", exc)
        posture = None
    if not posture:
        return "unknown"
    return _disk_encryption_from_counts(posture.get("disk_encryption"))


def _collect_macos_disk_encryption() -> str:
    """Return the macOS FileVault state: yes, no, or unknown."""
    raw = _run(["fdesetup", "status"])
    if raw is None:
        return "unknown"
    lowered = raw.lower()
    if "filevault is on" in lowered:
        return "yes"
    if "filevault is off" in lowered:
        return "no"
    return "unknown"


def _collect_macos_secure_boot() -> str:
    """Return the macOS Secure Boot state: yes, no, or unknown."""
    raw = _run(["system_profiler", "SPiBridgeDataType", "-json"])
    if not raw:
        raw = _run(["system_profiler", "SPHardwareDataType", "-json"])
    if not raw:
        return "unknown"
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.debug("Unparseable macOS hardware profile")
        return "unknown"
    entries = None
    if isinstance(data, dict):
        entries = data.get("SPiBridgeDataType") or data.get("SPHardwareDataType")
    if not isinstance(entries, list):
        return "unknown"
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for key, value in entry.items():
            if "secure" not in str(key).lower() or "boot" not in str(key).lower():
                continue
            normalized = str(value).lower()
            if "no security" in normalized:
                return "no"
            if "security" in normalized:
                return "yes"
    return "unknown"


def _collect_linux_disk_encryption() -> str:
    """Return whether any Linux block device is a dm-crypt/LUKS volume."""
    raw = _run(["lsblk", "-rno", "TYPE"])
    if raw is None:
        return "unknown"
    types = [line.strip().lower() for line in raw.splitlines() if line.strip()]
    if "crypt" in types:
        return "yes"
    if types:
        return "no"
    return "unknown"


def _collect_linux_secure_boot() -> str:
    """Return the Linux Secure Boot state: yes, no, or unknown."""
    if shutil.which("mokutil") is not None:
        raw = _run(["mokutil", "--sb-state"])
        if raw is not None:
            lowered = raw.lower()
            if "enabled" in lowered:
                return "yes"
            if "disabled" in lowered:
                return "no"
    efivars = Path("/sys/firmware/efi/efivars")
    try:
        candidates = list(efivars.glob("SecureBoot-*"))
    except OSError:
        candidates = []
    for path in candidates:
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if data:
            if data[0] == 1:
                return "yes"
            if data[0] == 0:
                return "no"
    return "unknown"


def _collect_disk_encryption(system: str) -> str:
    """Return the disk-encryption state for ``system``."""
    if system == "windows":
        return _collect_windows_disk_encryption()
    if system == "darwin":
        return _collect_macos_disk_encryption()
    if system == "linux":
        return _collect_linux_disk_encryption()
    return "unknown"


def _collect_secure_boot(system: str) -> str:
    """Return the Secure Boot state for ``system``."""
    if system == "windows":
        return _collect_windows_secure_boot()
    if system == "darwin":
        return _collect_macos_secure_boot()
    if system == "linux":
        return _collect_linux_secure_boot()
    return "unknown"


# Pending reboot and pending OS update count. These are slow, best-effort
# signals collected on the same cycle as the firewall and OS update age.
_WINDOWS_PENDING_REBOOT_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$pending=$false;"
    "if (Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\"
    "WindowsUpdate\\Auto Update\\RebootRequired') { $pending=$true }"
    "if (Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\"
    "Component Based Servicing\\RebootPending') { $pending=$true }"
    "$pfro=(Get-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\"
    "Session Manager' -Name PendingFileRenameOperations "
    "-ErrorAction SilentlyContinue).PendingFileRenameOperations;"
    "if ($pfro) { $pending=$true }"
    "[pscustomobject]@{pending=$pending}|ConvertTo-Json -Compress"
)
_WINDOWS_PENDING_UPDATES_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$job = Start-Job -ScriptBlock {"
    " try {"
    "  $s = New-Object -ComObject Microsoft.Update.Session;"
    "  $q = $s.CreateUpdateSearcher();"
    "  $r = $q.Search(\"IsInstalled=0 and Type='Software'\");"
    "  $r.Updates.Count"
    " } catch { $null }"
    "};"
    "if (Wait-Job $job -Timeout 10) {"
    " $result = Receive-Job $job;"
    " Remove-Job $job -Force;"
    " $result"
    "} else {"
    " Stop-Job $job;"
    " Remove-Job $job -Force;"
    " $null"
    "}"
)


def _collect_windows_pending_reboot() -> str:
    """Return the Windows pending-reboot state: yes, no, or unknown."""
    raw = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WINDOWS_PENDING_REBOOT_SCRIPT,
        ]
    )
    if not raw:
        return "unknown"
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.debug("Unparseable Windows pending-reboot status: %s", raw)
        return "unknown"
    if not isinstance(data, dict):
        return "unknown"
    return _yes_no(data.get("pending"))


def _collect_windows_pending_update_count() -> Optional[int]:
    """Return the number of pending Windows updates, or ``None``."""
    raw = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WINDOWS_PENDING_UPDATES_SCRIPT,
        ]
    )
    if raw is None:
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    if value < 0:
        return None
    return value


def _collect_macos_pending_reboot() -> str:
    """Return the macOS pending-reboot state from ``softwareupdate``."""
    raw = _run(["softwareupdate", "--list"], accept_nonzero=True)
    if raw is None:
        return "unknown"
    lowered = raw.lower()
    if "restart" in lowered:
        return "yes"
    return "no"


def _collect_macos_pending_update_count() -> Optional[int]:
    """Return the number of pending macOS updates, or ``None``."""
    raw = _run(["softwareupdate", "--list"], accept_nonzero=True)
    if raw is None:
        return None
    count = 0
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("*") or "label:" in stripped.lower():
            count += 1
    # ``softwareupdate --list`` prints a header line containing "Label:" in
    # older macOS versions; guard against a zero-count false negative by
    # requiring at least one match to have been found.
    return count if count > 0 else 0


def _collect_linux_pending_reboot() -> str:
    """Return the Linux pending-reboot state."""
    if Path("/var/run/reboot-required").is_file():
        return "yes"
    if shutil.which("needs-restarting") is not None:
        raw = _run(["needs-restarting", "-r"], accept_nonzero=True)
        if raw is not None:
            lowered = raw.lower()
            if "reboot is required" in lowered or "should reboot" in lowered:
                return "yes"
            if "reboot is not required" in lowered or "no reboot" in lowered:
                return "no"
            return "unknown"
    # No indicator file and no helper: treat absence as "no reboot required"
    # on Debian/Ubuntu-style hosts where the file is the standard signal.
    if Path("/var/run/reboot-required").exists() is False:
        return "no"
    return "unknown"


def _collect_linux_pending_update_count() -> Optional[int]:
    """Return the number of pending Linux updates, or ``None``."""
    # apt / apt-get
    if shutil.which("apt-get") is not None:
        raw = _run(["apt-get", "-s", "upgrade"], accept_nonzero=True)
        if raw is not None:
            match = re.search(r"(\d+)\s+upgraded", raw)
            if match:
                try:
                    return int(match.group(1))
                except ValueError:
                    pass
    # pacman
    if shutil.which("checkupdates") is not None:
        raw = _run(["checkupdates"], accept_nonzero=True)
        if raw is not None:
            lines = [line for line in raw.splitlines() if line.strip()]
            return len(lines)
    # dnf
    if shutil.which("dnf") is not None:
        raw = _run(["dnf", "check-update", "-q"], accept_nonzero=True)
        if raw is not None:
            lines = [line for line in raw.splitlines() if line.strip()]
            return len(lines)
    return None


def _collect_pending_reboot(system: str) -> str:
    """Return the pending-reboot state for ``system``."""
    if system == "windows":
        return _collect_windows_pending_reboot()
    if system == "darwin":
        return _collect_macos_pending_reboot()
    if system == "linux":
        return _collect_linux_pending_reboot()
    return "unknown"


def _collect_pending_update_count(system: str) -> Optional[int]:
    """Return the pending-update count for ``system``."""
    if system == "windows":
        return _collect_windows_pending_update_count()
    if system == "darwin":
        return _collect_macos_pending_update_count()
    if system == "linux":
        return _collect_linux_pending_update_count()
    return None


def _monitored_service_name(config: Optional[Dict[str, Any]]) -> Optional[str]:
    """Return the configured service name to monitor, if any."""
    if isinstance(config, dict):
        name = config.get("monitored_service_name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    # Fall back to the agent config file so collectors work without arguments.
    try:
        data = json.loads(_AGENT_CONFIG_FILE.read_text())
        if isinstance(data, dict):
            name = data.get("monitored_service_name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    except (OSError, ValueError):
        pass
    return None


def _collect_windows_app_service(name: str) -> str:
    """Return the Windows service/process state: running, stopped, or unknown."""
    raw = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            (
                "$ErrorActionPreference='SilentlyContinue';"
                f"$s=Get-Service -Name '{name}' -ErrorAction SilentlyContinue;"
                "if ($s) { $s.Status } else {"
                f" $p=Get-Process -Name '{name}' -ErrorAction SilentlyContinue;"
                " if ($p) { 'Running' } else { 'Stopped' }"
                "}"
            ),
        ]
    )
    if raw is None:
        return "unknown"
    normalized = raw.strip().lower()
    if normalized in {"running", "run"}:
        return "running"
    if normalized in {"stopped", "stop"}:
        return "stopped"
    return "unknown"


def _collect_macos_app_service(name: str) -> str:
    """Return the macOS process state: running, stopped, or unknown."""
    raw = _run(["pgrep", "-x", name], accept_nonzero=True)
    if raw is None:
        # pgrep missing or errored
        if shutil.which("pgrep") is None:
            return "unknown"
        return "stopped"
    if raw.strip():
        return "running"
    return "stopped"


def _collect_linux_app_service(name: str) -> str:
    """Return the Linux service/process state: running, stopped, or unknown."""
    if shutil.which("systemctl") is not None:
        raw = _run(["systemctl", "is-active", name], accept_nonzero=True)
        if raw is not None:
            normalized = raw.strip().lower()
            if normalized == "active":
                return "running"
            if normalized in {"inactive", "failed", "deactivating"}:
                return "stopped"
    if shutil.which("pgrep") is not None:
        raw = _run(["pgrep", "-x", name], accept_nonzero=True)
        if raw is None:
            return "stopped"
        if raw.strip():
            return "running"
        return "stopped"
    return "unknown"


def _collect_app_service_status(system: str, name: Optional[str]) -> str:
    """Return the monitored service state for ``system``."""
    if not name:
        return "unknown"
    if system == "windows":
        return _collect_windows_app_service(name)
    if system == "darwin":
        return _collect_macos_app_service(name)
    if system == "linux":
        return _collect_linux_app_service(name)
    return "unknown"


def _collect_clock_skew(config: Optional[Dict[str, Any]]) -> Optional[int]:
    """Return the agent clock skew in seconds relative to the backend, or None."""
    backend_url = None
    if isinstance(config, dict):
        backend_url = config.get("backend_url")
    if not isinstance(backend_url, str) or not backend_url.strip():
        return None
    import email.utils
    import urllib.error
    import urllib.request

    url = backend_url.rstrip("/") + "/"

    def _date_header(**kwargs: Any) -> Optional[str]:
        request = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(  # noqa: S310
                request, timeout=5.0, **kwargs
            ) as response:
                value = response.headers.get("Date")
                return value if isinstance(value, str) else None
        except urllib.error.HTTPError as exc:
            # Even error responses carry a Date header we can use.
            value = exc.headers.get("Date") if exc.headers else None
            return value if isinstance(value, str) else None

    try:
        try:
            date_header = _date_header()
        except Exception:
            if not url.lower().startswith("https://"):
                raise
            # macOS Python installs often lack a system CA bundle; retry with
            # certifi (already a runtime dependency via httpx) so HTTPS
            # backends still yield a clock-skew reading.
            import ssl

            import certifi

            context = ssl.create_default_context(cafile=certifi.where())
            date_header = _date_header(context=context)
        if not date_header:
            return None
        server_time = email.utils.parsedate_to_datetime(date_header)
        if server_time is None:
            return None
        if server_time.tzinfo is None:
            server_time = server_time.replace(tzinfo=timezone.utc)
        skew = (datetime.now(timezone.utc) - server_time).total_seconds()
        return int(skew)
    except Exception as exc:  # noqa: BLE001 - best-effort
        logger.debug("Clock skew collection failed: %s", exc)
        return None


def _wifi_band_from_channel(channel: Optional[int]) -> Optional[str]:
    if channel is None:
        return None
    if channel <= 14:
        return "2.4GHz"
    if channel <= 165:
        return "5GHz"
    return "6GHz"


def _collect_wifi(system: str) -> Tuple[Optional[str], Optional[int]]:
    channel = None
    band = None
    if system == "windows":
        raw = _run(["netsh", "wlan", "show", "interfaces"])
        if raw:
            for line in raw.splitlines():
                if ":" in line:
                    key, _, value = line.partition(":")
                    if key.strip().lower() == "channel":
                        try:
                            channel = int(value.strip())
                        except ValueError:
                            channel = None
    elif system == "darwin":
        raw = _run(["system_profiler", "SPAirPortDataType", "-json"])
        if raw:
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                data = None
            entries = data.get("SPAirPortDataType") if isinstance(data, dict) else None
            if isinstance(entries, list):
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    interfaces = entry.get("spairport_airport_interfaces")
                    if not isinstance(interfaces, list):
                        continue
                    for interface in interfaces:
                        if not isinstance(interface, dict):
                            continue
                        current = interface.get("spairport_current_network_information")
                        if not isinstance(current, dict):
                            continue
                        ch_raw = current.get("spairport_network_channel")
                        if not isinstance(ch_raw, str):
                            continue
                        # Modern macOS: "40 (5GHz, 160MHz)". Older versions
                        # exposed a plain numeric channel string.
                        match = re.match(r"\s*(\d+)", ch_raw)
                        if match:
                            try:
                                channel = int(match.group(1))
                            except ValueError:
                                channel = None
                        band_match = re.search(
                            r"(\d+(?:\.\d+)?)\s*GHz", ch_raw, re.IGNORECASE
                        )
                        if band_match:
                            band = f"{band_match.group(1)}GHz"
                        if channel is not None:
                            break
                    if channel is not None:
                        break
    elif system == "linux":
        if shutil.which("iw") is not None:
            raw = _run(["iw", "dev"])
            if raw:
                for line in raw.splitlines():
                    line = line.strip()
                    if line.startswith("channel "):
                        parts = line.split()
                        if len(parts) >= 2:
                            try:
                                channel = int(parts[1])
                            except ValueError:
                                channel = None
        if channel is None and shutil.which("iwconfig") is not None:
            raw = _run(["iwconfig"])
            if raw:
                import re as _re

                match = _re.search(r"Channel[= ]+(\d+)", raw, _re.IGNORECASE)
                if match:
                    try:
                        channel = int(match.group(1))
                    except ValueError:
                        channel = None
    if band is None:
        band = _wifi_band_from_channel(channel)
    return band, channel


def _collect_interface_errors(system: str) -> Optional[int]:
    try:
        import psutil

        counters = psutil.net_io_counters(pernic=True)
    except Exception:  # noqa: BLE001
        return None
    total = 0
    found = False
    for name, stats in (counters or {}).items():
        if name.lower().startswith("lo"):
            continue
        try:
            total += int(getattr(stats, "errin", 0) or 0) + int(
                getattr(stats, "errout", 0) or 0
            )
            found = True
        except (TypeError, ValueError):
            continue
    return total if found else None


def _collect_packet_loss(config: Optional[Dict[str, Any]]) -> Optional[float]:
    backend_url = None
    if isinstance(config, dict):
        backend_url = config.get("backend_url")
    host = None
    if isinstance(backend_url, str):
        import urllib.parse

        try:
            host = urllib.parse.urlparse(backend_url).hostname
        except ValueError:
            host = None
    if not host:
        return None
    import re as _re

    if sys.platform.startswith("win"):
        raw = _run(["ping", "-n", "3", "-w", "1000", host], accept_nonzero=True)
    elif sys.platform == "darwin":
        raw = _run(["ping", "-c", "3", "-t", "2", host], accept_nonzero=True)
    else:
        raw = _run(["ping", "-c", "3", "-W", "2", host], accept_nonzero=True)
    if raw is None:
        return None
    match = _re.search(r"(\d+)%\s*loss", raw, _re.IGNORECASE)
    if not match:
        match = _re.search(r"(\d+)%\s*packet loss", raw, _re.IGNORECASE)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return None
    return None


def _network_quality_status(
    interface_errors: Optional[int], packet_loss: Optional[float]
) -> str:
    if interface_errors is None and packet_loss is None:
        return "unknown"
    from homepot.agent.utils.alerts import get_alert_thresholds

    thresholds = get_alert_thresholds()
    errors_poor = thresholds["network_errors_poor"]
    loss_poor = thresholds["packet_loss_poor_percent"]
    poor = False
    fair = False
    if isinstance(interface_errors, int):
        if interface_errors > errors_poor:
            poor = True
        elif interface_errors > 0:
            fair = True
    if isinstance(packet_loss, (int, float)) and not isinstance(packet_loss, bool):
        if packet_loss > loss_poor:
            poor = True
        elif packet_loss > 0:
            fair = True
    if poor:
        return "poor"
    if fair:
        return "fair"
    return "good"


def _collect_windows_smart_disk() -> str:
    """Return the Windows physical disk health: healthy, warning, failing, unknown."""
    raw = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$ErrorActionPreference='SilentlyContinue';"
            "$d=Get-PhysicalDisk -ErrorAction SilentlyContinue;"
            "if ($d) { ($d | Select-Object -ExpandProperty HealthStatus) -join ',' }",
        ]
    )
    if not raw:
        return "unknown"
    lowered = raw.lower()
    if "unhealthy" in lowered or "failed" in lowered:
        return "failing"
    if "warning" in lowered:
        return "warning"
    if "healthy" in lowered:
        return "healthy"
    return "unknown"


def _collect_macos_smart_disk() -> str:
    """Return the macOS SMART status: healthy, failing, or unknown."""
    raw = _run(["diskutil", "info", "/"])
    if raw is None:
        return "unknown"
    lowered = raw.lower()
    if "smart status" in lowered:
        if "verified" in lowered or "passed" in lowered:
            return "healthy"
        if "failing" in lowered or "failed" in lowered:
            return "failing"
        if "warning" in lowered:
            return "warning"
    return "unknown"


def _collect_linux_smart_disk() -> str:
    """Return the Linux SMART status via smartctl, or unknown."""
    if shutil.which("smartctl") is None:
        return "unknown"
    # Pick the first disk.
    disk = None
    if shutil.which("lsblk") is not None:
        raw = _run(["lsblk", "-dn", "-o", "NAME,TYPE"])
        if raw:
            for line in raw.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "disk":
                    disk = parts[0]
                    break
    if disk is None:
        disk = "sda"
    raw = _run(["smartctl", "-H", f"/dev/{disk}"], accept_nonzero=True)
    if raw is None:
        return "unknown"
    lowered = raw.lower()
    if "passed" in lowered:
        return "healthy"
    if "failed" in lowered:
        return "failing"
    return "unknown"


def _collect_smart_disk(system: str) -> str:
    """Return the SMART disk health for ``system``."""
    if system == "windows":
        return _collect_windows_smart_disk()
    if system == "darwin":
        return _collect_macos_smart_disk()
    if system == "linux":
        return _collect_linux_smart_disk()
    return "unknown"


def _collect_windows_thermal_throttling() -> str:
    """Return whether Windows is thermally throttling via the elevated op.

    The passive cooling limit is only readable through the elevated posture
    query; without it the signal degrades to ``unknown``.
    """
    try:
        from homepot.agent.utils.elevation import collect_posture

        posture = collect_posture()
    except Exception as exc:  # noqa: BLE001 - never break posture collection
        logger.debug("Elevated posture collection failed: %s", exc)
        posture = None
    if not posture:
        return "unknown"
    value = posture.get("thermal_throttling")
    if value in ("yes", "no"):
        return str(value)
    return "unknown"


def _parse_macos_thermal_pressure(raw: Optional[str]) -> Optional[str]:
    """Map ``powermetrics --samplers thermal`` pressure to yes/no."""
    if not raw:
        return None
    match = re.search(r"Current pressure level:\s*([A-Za-z]+)", raw)
    if not match:
        return None
    level = match.group(1).strip().lower()
    if level == "nominal":
        return "no"
    if level in {
        "fair",
        "moderate",
        "serious",
        "heavy",
        "critical",
        "trapping",
        "sleeping",
    }:
        return "yes"
    return None


def _collect_macos_thermal_throttling() -> str:
    """Return whether macOS is thermally throttling.

    ``pmset -g therm`` reports an explicit CPU speed limit on Intel Macs and
    some older releases. Apple Silicon does not record one; when running as
    root the packaged service falls back to ``powermetrics`` thermal pressure
    (Nominal means no throttling, higher pressure levels mean throttling).
    """
    raw = _run(["pmset", "-g", "therm"])
    if raw is not None:
        for line in raw.splitlines():
            if "cpu_speed_limit" in line.lower():
                parts = line.split()
                if parts:
                    try:
                        value = int(parts[-1])
                    except ValueError:
                        break
                    if value < 100:
                        return "yes"
                    return "no"
    geteuid = getattr(os, "geteuid", None)
    if (
        geteuid is not None
        and geteuid() == 0
        and shutil.which("powermetrics") is not None
    ):
        pressure = _run(
            ["powermetrics", "--samplers", "thermal", "-n", "1", "-i", "100"]
        )
        parsed = _parse_macos_thermal_pressure(pressure)
        if parsed is not None:
            return parsed
    return "unknown"


def _collect_linux_thermal_throttling() -> str:
    """Return whether Linux has recorded CPU thermal throttling."""
    for name in ("core_throttle_count", "package_throttle_count"):
        path = Path(f"/sys/devices/system/cpu/cpu0/thermal_throttle/{name}")
        try:
            value = int(path.read_text().strip())
        except (OSError, ValueError):
            continue
        if value > 0:
            return "yes"
        return "no"
    return "unknown"


def _collect_thermal_throttling(system: str) -> str:
    """Return the thermal throttling state for ``system``."""
    if system == "windows":
        return _collect_windows_thermal_throttling()
    if system == "darwin":
        return _collect_macos_thermal_throttling()
    if system == "linux":
        return _collect_linux_thermal_throttling()
    return "unknown"


def collect_security_posture(
    include_slow: bool = True, config: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Collect the non-elevated security signals for this host.

    Fast signals (``av_status``, ``av_real_time_protection``,
    ``av_definitions_age_days``, ``active_threat_count``) are always collected.
    The firewall, OS security-update age, and agent file digest are slow
    signals: they are collected only when ``include_slow`` is true, so callers
    running fast checks more often can keep a cached value. Unsupported or
    unreadable values degrade to ``unknown``/``None`` so the caller can always
    attach the record to telemetry.
    """
    system = platform.system().lower()
    try:
        if system == "windows":
            posture = _collect_windows()
        elif system == "darwin":
            posture = _collect_macos()
        elif system == "linux":
            posture = _collect_linux()
        else:
            posture = _unknown_posture()
    except Exception as exc:  # noqa: BLE001 - collector must never break telemetry
        logger.debug("Security posture collection failed: %s", exc)
        posture = _unknown_posture()

    service_name = _monitored_service_name(config)
    try:
        posture["app_service_status"] = _collect_app_service_status(
            system, service_name
        )
    except Exception as exc:  # noqa: BLE001 - keep other signals on failure
        logger.debug("App service collection failed: %s", exc)
        posture["app_service_status"] = "unknown"
    if service_name is not None:
        posture["app_service_name"] = service_name

    # Network quality (Wi-Fi band/channel and interface errors are fast;
    # packet loss is a slow network probe.)
    try:
        band, channel = _collect_wifi(system)
        if band is not None:
            posture["wifi_band"] = band
        if channel is not None:
            posture["wifi_channel"] = channel
    except Exception as exc:  # noqa: BLE001
        logger.debug("Wi-Fi quality collection failed: %s", exc)
    try:
        errors = _collect_interface_errors(system)
        if errors is not None:
            posture["network_interface_errors"] = errors
    except Exception as exc:  # noqa: BLE001
        logger.debug("Interface error collection failed: %s", exc)
    if include_slow:
        try:
            loss = _collect_packet_loss(config)
            if loss is not None:
                posture["packet_loss_percent"] = loss
        except Exception as exc:  # noqa: BLE001
            logger.debug("Packet loss collection failed: %s", exc)
    errors = posture.get("network_interface_errors")
    loss = posture.get("packet_loss_percent")
    posture["network_quality_status"] = _network_quality_status(
        errors if isinstance(errors, int) else None,
        loss if isinstance(loss, (int, float)) and not isinstance(loss, bool) else None,
    )

    if include_slow:
        try:
            posture["firewall_status"] = _collect_firewall(system)
        except Exception as exc:  # noqa: BLE001 - keep fast signals on failure
            logger.debug("Firewall posture collection failed: %s", exc)
            posture["firewall_status"] = "unknown"
        try:
            posture["os_security_update_age_days"] = _collect_os_update_age(system)
        except Exception as exc:  # noqa: BLE001 - keep other signals on failure
            logger.debug("OS update age collection failed: %s", exc)
            posture["os_security_update_age_days"] = None
        try:
            posture.update(_collect_agent_integrity())
        except Exception as exc:  # noqa: BLE001 - keep other signals on failure
            logger.debug("Agent integrity collection failed: %s", exc)
            posture.update(_integrity_result(None, None, None))
        try:
            posture["disk_encryption_status"] = _collect_disk_encryption(system)
        except Exception as exc:  # noqa: BLE001 - keep other signals on failure
            logger.debug("Disk encryption collection failed: %s", exc)
            posture["disk_encryption_status"] = "unknown"
        try:
            posture["secure_boot_status"] = _collect_secure_boot(system)
        except Exception as exc:  # noqa: BLE001 - keep other signals on failure
            logger.debug("Secure Boot collection failed: %s", exc)
            posture["secure_boot_status"] = "unknown"
        try:
            posture["pending_reboot"] = _collect_pending_reboot(system)
        except Exception as exc:  # noqa: BLE001 - keep other signals on failure
            logger.debug("Pending reboot collection failed: %s", exc)
            posture["pending_reboot"] = "unknown"
        try:
            posture["pending_update_count"] = _collect_pending_update_count(system)
        except Exception as exc:  # noqa: BLE001 - keep other signals on failure
            logger.debug("Pending update count collection failed: %s", exc)
            posture["pending_update_count"] = None
        try:
            posture["clock_skew_seconds"] = _collect_clock_skew(config)
        except Exception as exc:  # noqa: BLE001 - keep other signals on failure
            logger.debug("Clock skew collection failed: %s", exc)
            posture["clock_skew_seconds"] = None
        try:
            posture["smart_disk_status"] = _collect_smart_disk(system)
        except Exception as exc:  # noqa: BLE001 - keep other signals on failure
            logger.debug("SMART disk collection failed: %s", exc)
            posture["smart_disk_status"] = "unknown"
        try:
            posture["thermal_throttling"] = _collect_thermal_throttling(system)
        except Exception as exc:  # noqa: BLE001 - keep other signals on failure
            logger.debug("Thermal throttling collection failed: %s", exc)
            posture["thermal_throttling"] = "unknown"
    return posture
