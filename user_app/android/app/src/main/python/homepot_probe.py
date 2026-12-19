"""Build-proof probe for the embedded Python runtime.

This module is temporary scaffolding for the Chaquopy build proof. It reports
the interpreter version, the third-party packages the agent runtime depends on,
and the device ABI so CI can assert the APK carries a working embedded Python
on the API 37 emulator. The runtime slice replaces it with the staged
``homepot.agent`` modules.
"""

import importlib.metadata
import json
import platform
import sys

REQUIRED_PACKAGES = ("httpx", "psutil", "platformdirs")


def _package_versions() -> dict[str, str]:
    """Return installed versions for the runtime packages, or ``missing``."""
    versions: dict[str, str] = {}
    for name in REQUIRED_PACKAGES:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = "missing"
    return versions


def probe() -> str:
    """Return a JSON string describing the embedded Python runtime.

    The Java plugin and the instrumented test call this through Chaquopy. The
    JSON shape is deliberately flat so both callers can assert on it without
    parsing Python objects.
    """
    return json.dumps(
        {
            "python": sys.version.split()[0],
            "implementation": platform.python_implementation(),
            "abi": platform.machine(),
            "platform_system": platform.system(),
            "packages": _package_versions(),
        },
        sort_keys=True,
    )
