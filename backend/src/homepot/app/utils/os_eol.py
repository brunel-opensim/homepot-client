"""Best-effort OS end-of-life lookup for device compliance.

The table below is a small, manually maintained map of common operating-system
releases to their standard-support end-of-life dates. It is intentionally
conservative: an OS that cannot be matched degrades to ``unknown`` rather than
claiming support or end-of-life. Refresh this table (and the matching rules)
when new releases ship.
"""

from datetime import datetime, timezone
import re
from typing import Optional, Tuple

# OS family/version -> ISO date (YYYY-MM-DD) of standard support end-of-life.
_OS_EOL: dict[str, str] = {
    "windows 10": "2025-10-14",
    "windows 11": "2031-10-13",
    "macos 12": "2024-09-16",
    "macos 13": "2024-09-16",
    "macos 14": "2025-09-15",
    "macos 15": "2026-09-14",
    "ubuntu 20.04": "2025-04-02",
    "ubuntu 22.04": "2027-04-01",
    "ubuntu 24.04": "2029-04-01",
    "debian 11": "2024-08-14",
    "debian 12": "2026-06-10",
    "android 13": "2026-08-01",
    "android 14": "2027-08-01",
    "ios 17": "2026-09-01",
}


def _normalize(os_details: Optional[str]) -> Optional[str]:
    if not isinstance(os_details, str) or not os_details.strip():
        return None
    text = os_details.strip().lower()
    # Windows 10/11
    m = re.search(r"windows\s*(\d+)", text)
    if m:
        return f"windows {m.group(1)}"
    # macOS 12/13/14/15 (Monterey/Ventura/Sonoma/Sequoia)
    m = re.search(r"macos\s*(\d+)", text)
    if m:
        return f"macos {m.group(1)}"
    # Ubuntu/Debian with version
    m = re.search(r"(ubuntu|debian)\s*(\d+(?:\.\d+)?)", text)
    if m:
        family = m.group(1)
        version = m.group(2)
        if "." not in version and family == "ubuntu":
            # ubuntu 22 -> 22.04? keep as-is if no dot
            pass
        return f"{family} {version}"
    # Android/iOS
    m = re.search(r"(android|ios)\s*(\d+)", text)
    if m:
        return f"{m.group(1)} {m.group(2)}"
    return None


def os_eol_info(os_details: Optional[str]) -> Tuple[str, Optional[str]]:
    """Return (status, eol_date_iso) for ``os_details``.

    ``status`` is ``supported``, ``eol``, or ``unknown``.
    """
    key = _normalize(os_details)
    if key is None or key not in _OS_EOL:
        return "unknown", None
    eol_date = _OS_EOL[key]
    try:
        eol = datetime.strptime(eol_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return "unknown", eol_date
    now = datetime.now(timezone.utc)
    status = "eol" if now >= eol else "supported"
    return status, eol_date
