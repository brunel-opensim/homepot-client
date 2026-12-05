"""Non-elevated security-posture collectors for the real device agent.

The collectors are intentionally best-effort. A missing tool, an unsupported
platform, or a permission failure degrades the affected signal to ``unknown``
(or ``None`` for numeric values) instead of raising, so the telemetry loop can
always ship a payload. See ``docs/anomaly-detection.md`` for the signal model.

Antivirus, definitions age, active-threat counts, and the firewall state are
collected here. Agent file integrity and OS security-update age are added in
later changes.
"""

import json
import logging
from pathlib import Path
import platform
import shutil
import subprocess  # noqa: S404 - fixed argv, no shell
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_COMMAND_TIMEOUT_SECONDS = 15.0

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
_WINDOWS_FIREWALL_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$p=Get-NetFirewallProfile -Profile Public -ErrorAction SilentlyContinue;"
    "if ($p) { [pscustomobject]@{enabled=$p.Enabled}|ConvertTo-Json -Compress }"
)

# Linux firewall backends we recognise. The first installed backend whose unit
# is active marks the host as protected.
_LINUX_FIREWALL_UNITS: Tuple[Tuple[str, str], ...] = (
    ("ufw", "ufw"),
    ("firewall-cmd", "firewalld"),
)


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
    """Map a boolean-like value to ``yes``/``no``/``unknown``."""
    if value is True:
        return "yes"
    if value is False:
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


def _collect_macos() -> Dict[str, Any]:
    """Report macOS XProtect as enabled; expose no age or threat count."""
    posture = _unknown_posture()
    # XProtect ships with macOS and cannot be disabled like a standalone AV.
    posture["av_status"] = "yes"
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


def collect_security_posture(include_slow: bool = True) -> Dict[str, Any]:
    """Collect the non-elevated security signals for this host.

    Fast signals (``av_status``, ``av_real_time_protection``,
    ``av_definitions_age_days``, ``active_threat_count``) are always collected.
    The firewall is a slow signal: it is collected only when ``include_slow``
    is true, so callers running fast checks more often can keep a cached value.
    Unsupported or unreadable values degrade to ``unknown``/``None`` so the
    caller can always attach the record to telemetry.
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

    if include_slow:
        try:
            posture["firewall_status"] = _collect_firewall(system)
        except Exception as exc:  # noqa: BLE001 - keep fast signals on failure
            logger.debug("Firewall posture collection failed: %s", exc)
            posture["firewall_status"] = "unknown"
    return posture
