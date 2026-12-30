"""Operating-system identity helpers for the HOMEPOT agent.

Detects Android even though Python on Android (including Termux) commonly
reports ``platform.system() == "Linux"``. Android devices must register as
``Android <version>`` so the backend derives the Android capability map
(``root_access: False``) and the FCM push channel instead of Linux defaults.
"""

import os
from pathlib import Path
import platform
import shutil
import subprocess  # noqa: S404 - read-only Android property lookup
from typing import Optional, Tuple

from homepot.agent.android_bridge import (
    get_android_release,
    is_android_runtime_configured,
)

_ANDROID_BUILD_PROP = "/system/build.prop"
_ANDROID_ENV_SIGNALS = (
    "ANDROID_ROOT",
    "ANDROID_DATA",
    "ANDROID_BOOTLOGO",
    "TERMUX_VERSION",
)
_GETPROP_TIMEOUT_SECONDS = 2.0


def _build_prop_path() -> Path:
    """Return the Android ``build.prop`` path (patchable in tests)."""
    return Path(_ANDROID_BUILD_PROP)


def is_android() -> bool:
    """Return True when running on Android, including inside Termux."""
    if is_android_runtime_configured():
        return True
    if platform.system().lower() == "android":
        return True
    if any(os.environ.get(signal) for signal in _ANDROID_ENV_SIGNALS):
        return True
    if "com.termux" in os.environ.get("PREFIX", ""):
        return True
    try:
        return _build_prop_path().is_file()
    except (OSError, NotImplementedError):
        # Some unit tests simulate Windows by patching os.name to "nt", which
        # makes pathlib refuse to construct a POSIX Path on non-Windows hosts.
        return False


def is_windows() -> bool:
    """Return True when the host is a Windows device."""
    system = platform.system().strip().lower()
    return os.name == "nt" or system in ("windows", "win32", "win64", "nt")


def is_macos() -> bool:
    """Return True when the host is a macOS device."""
    return platform.system().strip().lower() == "darwin"


def is_linux() -> bool:
    """Return True when the host reports Linux.

    Android can also report ``platform.system() == "Linux"``. Callers that
    distinguish Android from Linux must check :func:`is_android` first; use
    :func:`host_os_family` when they want the canonical four-way family.
    """
    return platform.system().strip().lower() == "linux"


def host_os_family() -> Optional[str]:
    """Return the canonical host OS family, or ``None`` when unknown.

    The returned value is one of ``windows``, ``macos``, ``linux``, or
    ``android``. Unknown platforms return ``None`` so command OS-support
    checks fail closed.
    """
    if is_android():
        return "android"
    if is_windows():
        return "windows"
    if is_macos():
        return "macos"
    if is_linux():
        return "linux"
    return None


def _normalise_android_version(raw: Optional[str]) -> Optional[str]:
    """Return a trimmed version string without a leading ``Android`` prefix."""
    if not raw:
        return None
    value = raw.strip()
    if not value:
        return None
    if value.lower().startswith("android"):
        value = value[len("android") :].strip(" :-")
    return value or None


def android_version_from_env() -> Optional[str]:
    """Return the Android version from the ``ANDROID_VERSION`` env var."""
    return _normalise_android_version(os.environ.get("ANDROID_VERSION"))


def android_version_from_build_prop() -> Optional[str]:
    """Return ``ro.build.version.release`` from ``/system/build.prop``."""
    try:
        text = _build_prop_path().read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() == "ro.build.version.release":
            return _normalise_android_version(value)
    return None


def android_version_from_getprop() -> Optional[str]:
    """Return the Android release reported by the ``getprop`` tool."""
    if shutil.which("getprop") is None:
        return None
    try:
        result = subprocess.run(  # noqa: S603, S607
            ["getprop", "ro.build.version.release"],
            capture_output=True,
            text=True,
            timeout=_GETPROP_TIMEOUT_SECONDS,
            check=False,
        )
    except Exception:  # noqa: BLE001 - best-effort host detail
        return None
    if result.returncode != 0:
        return None
    return _normalise_android_version(result.stdout)


def android_version_from_native() -> Optional[str]:
    """Return the Android release supplied by the native runtime bridge."""
    return _normalise_android_version(get_android_release())


def android_version() -> Optional[str]:
    """Return the detected Android version, or ``None`` when unknown."""
    return (
        android_version_from_native()
        or android_version_from_env()
        or android_version_from_build_prop()
        or android_version_from_getprop()
    )


def detect_os_name_and_version() -> Tuple[str, str]:
    """Return ``(os_name, os_version)`` with Android-aware detection."""
    if is_android():
        return "Android", android_version() or ""
    return platform.system(), platform.release()


def detect_os_details() -> str:
    """Return the OS details string used for device registration."""
    if is_android():
        version = android_version()
        return f"Android {version}" if version else "Android"
    system = platform.system().strip()
    release = platform.release().strip()
    return f"{system} {release}".strip()


def looks_like_android(os_details: Optional[str]) -> bool:
    """Return True when an ``os_details`` string already identifies Android."""
    return bool(os_details and "android" in os_details.lower())


def ensure_android_os_details(os_details: Optional[str]) -> str:
    """Return an Android identity on Android, preserving other hosts.

    On Android, a missing or non-Android ``os_details`` value (for example
    ``"Linux 6.1"`` reported by Python/Termux) is replaced with the detected
    Android identity. On other platforms an existing value is returned
    unchanged; a missing value is auto-detected.
    """
    if is_android():
        if looks_like_android(os_details):
            return str(os_details)
        return detect_os_details()
    if os_details:
        return os_details
    return detect_os_details()
