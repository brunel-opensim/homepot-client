"""Canonical OS family classification and capability derivation.

Single source of truth for mapping an ``os_details`` string to:
- a canonical OS family key (``"windows"``, ``"android"``, ``"ios"``,
  ``"linux"``, ``"macos"``),
- the device capabilities the OS can support,
- the push-notification channel the OS would use.

Both the backend (``homepot.app.schemas.permissions``) and the POS emulator
(``emulators/pos_engine.py``) import these helpers so the two never drift
apart. The module is kept stdlib-only on purpose: the frozen emulator bundles
this exact file through PyInstaller, so it must not depend on pydantic or any
other backend dependency.
"""

from typing import Dict, Optional

ALL_PERMISSION_KEYS = [
    "root_access",
    "manage_access",
    "command_execution",
    "process_monitoring",
    "filesystem_access",
    "network_monitoring",
]

# Every permission key supported by a full desktop agent. ``manage_access`` is
# the non-root Manage-tier consent used where the OS supports management but
# cannot grant root (Android), so it is not part of the desktop default.
DEFAULT_CAPABILITIES: Dict[str, bool] = {
    key: key != "manage_access" for key in ALL_PERMISSION_KEYS
}


def os_family(os_details: Optional[str]) -> Optional[str]:
    """Map an OS details string to a canonical OS family key.

    Returns one of ``"windows"``, ``"android"``, ``"ios"``, ``"linux"`` or
    ``"macos"``, or ``None`` for missing / unrecognised OS info. This is the
    single source of truth for OS classification, shared by the capability,
    push-channel and OS-icon derivation paths. Recognises both short tokens
    (``"linux"``) and versioned strings (``"Android 14"``, ``"macOS 14"``,
    ``"Windows 11"``) so emulators and simulated devices classify identically.
    """
    if not os_details:
        return None

    os_lower = os_details.lower()

    if any(kw in os_lower for kw in ("windows", "win32", "win64")):
        return "windows"
    if "android" in os_lower:
        return "android"
    if any(kw in os_lower for kw in ("ios", "ipados", "iphone os", "ipad")):
        return "ios"
    if any(
        kw in os_lower
        for kw in ("linux", "ubuntu", "debian", "fedora", "centos", "raspberry pi")
    ):
        return "linux"
    if any(kw in os_lower for kw in ("macos", "mac os", "darwin", "os x", "mac")):
        return "macos"
    return None


def derive_capabilities(os_details: Optional[str]) -> Dict[str, bool]:
    """Derive device capabilities from the OS details string.

    Maps known OS identifiers to the capabilities the OS can support.
    Returns all-``False`` for unrecognised or missing OS info.
    """
    family = os_family(os_details)

    if family in ("linux", "macos"):
        return dict(DEFAULT_CAPABILITIES)

    if family in ("android", "windows"):
        return {
            "root_access": True if family == "windows" else False,
            "manage_access": family == "android",
            "command_execution": True,
            "process_monitoring": True,
            "filesystem_access": True,
            "network_monitoring": True,
        }

    if family == "ios":
        return {
            "root_access": False,
            "manage_access": False,
            "command_execution": False,
            "process_monitoring": False,
            "filesystem_access": False,
            "network_monitoring": True,
        }

    return {k: False for k in ALL_PERMISSION_KEYS}


def resolve_capabilities(
    os_details: Optional[str], stored: Optional[Dict[str, bool]] = None
) -> Dict[str, bool]:
    """Return authoritative capabilities for a known OS, else stored fallback.

    Derived capabilities are authoritative for a recognised OS family so an
    outdated stored capability map cannot keep exposing ``root_access`` on
    Android or hide ``manage_access`` from it. Stored capabilities are only
    used as a fallback when the OS string is missing or unrecognised.
    """
    if os_family(os_details) is not None or not isinstance(stored, dict):
        return derive_capabilities(os_details)
    return {key: bool(stored.get(key, False)) for key in ALL_PERMISSION_KEYS}


def derive_push_channel(os_details: Optional[str]) -> Optional[str]:
    """Derive the push-notification channel from the OS details string.

    Mobile and push-capable OSes receive commands over a push transport (FCM
    on Android, WNS on Windows, APNs on iOS); all non-push OSes fall back to
    plain HTTP polling (``None``).
    """
    family = os_family(os_details)

    if family == "android":
        return "fcm"
    if family == "windows":
        return "wns"
    if family == "ios":
        return "apns"
    return None
