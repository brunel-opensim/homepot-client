"""Pin the published installer naming convention.

Desktop installers are named ``homepot-agent-<version>-<platform>-<arch>.<ext>``
so the platform and the architecture are readable from the filename alone — the
same shape the Android APK already uses
(``homepot-agent-<version>-android.apk``). Before this convention the Windows
installer inserted ``setup`` before the version and the macOS/Linux names had no
platform token.

``v0.3.58`` and earlier keep their legacy filenames in the release history; the
convention applies to the next publish. Renaming an already-published asset
would break its feed, its checksum entry and any technician link, so these tests
only assert the configuration used for future builds.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_JSON = ROOT / "user_app" / "package.json"


@pytest.fixture(scope="module")
def build_config() -> Dict[str, Any]:
    """Return the electron-builder ``build`` block from ``user_app/package.json``."""
    return json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))["build"]


@pytest.mark.parametrize(
    ("section", "platform"),
    [
        ("nsis", "windows"),
        ("msi", "windows"),
        ("mac", "macos"),
        ("linux", "linux"),
    ],
)
def test_desktop_artifact_names_carry_platform_and_arch(
    build_config: Dict[str, Any], section: str, platform: str
) -> None:
    """Each desktop target names its output ``<name>-<version>-<platform>-<arch>``."""
    artifact_name = build_config[section]["artifactName"]
    assert artifact_name == f"${{name}}-${{version}}-{platform}-${{arch}}.${{ext}}"


@pytest.mark.parametrize("section", ["nsis", "msi", "mac", "linux"])
def test_no_installer_uses_the_legacy_setup_token(
    build_config: Dict[str, Any], section: str
) -> None:
    """The ``setup`` token is gone: it made Windows the odd one out."""
    assert "setup" not in build_config[section]["artifactName"]
