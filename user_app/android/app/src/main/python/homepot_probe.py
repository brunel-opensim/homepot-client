"""Build-proof probe for the embedded Python runtime.

This module is temporary scaffolding for the Chaquopy build proof. It reports
the interpreter version, the third-party packages the agent runtime depends on,
and the device ABI so CI can assert the APK carries a working embedded Python
on the API 37 emulator. The runtime slice replaces it with the staged
``homepot.agent`` modules.
"""

import importlib
import importlib.metadata
import json
import platform
import sys

REQUIRED_PACKAGES = ("httpx", "psutil", "platformdirs")


def _package_status() -> dict[str, dict[str, object]]:
    """Import each runtime package and report whether it loaded.

    Importing is the point of the probe: a package with intact ``.dist-info``
    metadata can still fail at import when its native extension is missing or
    built for the wrong ABI, which is exactly the risk this proof must catch.
    """
    status: dict[str, dict[str, object]] = {}
    for name in REQUIRED_PACKAGES:
        try:
            importlib.import_module(name)
        except Exception as error:  # report any import failure to the caller
            status[name] = {
                "imported": False,
                "error": f"{type(error).__name__}: {error}",
            }
            continue
        try:
            version = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        status[name] = {"imported": True, "version": version}
    return status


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
            "packages": _package_status(),
        },
        sort_keys=True,
    )
