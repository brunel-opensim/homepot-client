"""Tests for Android-aware Python agent OS identity detection."""

import json
from pathlib import Path
import subprocess  # noqa: S404 - exercises the helper's subprocess call
import tempfile
from typing import Any
from unittest.mock import patch

import pytest

from homepot.agent.credential_storage import SimulationStorage
from homepot.agent.utils import device_dna, host_info, os_identity


@pytest.fixture(autouse=True)
def _clean_android_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate Android env vars and the build.prop path for every test."""
    for key in (
        "ANDROID_ROOT",
        "ANDROID_DATA",
        "ANDROID_BOOTLOGO",
        "TERMUX_VERSION",
        "ANDROID_VERSION",
        "PREFIX",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        os_identity, "_build_prop_path", lambda: tmp_path / "missing-build.prop"
    )


def test_non_android_host_keeps_platform_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A normal Linux host is not misidentified as Android."""
    monkeypatch.setattr(os_identity.platform, "system", lambda: "Linux")
    monkeypatch.setattr(os_identity.platform, "release", lambda: "6.8.0")
    assert os_identity.is_android() is False
    assert os_identity.detect_os_details() == "Linux 6.8.0"
    assert os_identity.detect_os_name_and_version() == ("Linux", "6.8.0")


def test_termux_prefix_implies_android(monkeypatch: pytest.MonkeyPatch) -> None:
    """Termux reports Linux predicates but is Android."""
    monkeypatch.setattr(os_identity.platform, "system", lambda: "Linux")
    monkeypatch.setenv("PREFIX", "/data/data/com.termux/files/usr")
    monkeypatch.setenv("ANDROID_VERSION", "14")
    assert os_identity.is_android() is True
    assert os_identity.detect_os_details() == "Android 14"


def test_android_env_signals_and_bare_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Android env signals detect Android even without a version."""
    monkeypatch.setattr(os_identity.platform, "system", lambda: "Linux")
    monkeypatch.setenv("ANDROID_ROOT", "/system")
    monkeypatch.setattr(os_identity.shutil, "which", lambda _name: None)
    assert os_identity.is_android() is True
    assert os_identity.detect_os_details() == "Android"


def test_android_version_from_build_prop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The build.prop release property supplies the Android version."""
    build_prop = tmp_path / "build.prop"
    build_prop.write_text(
        "ro.product.model=Pixel\nro.build.version.release=13\n", encoding="utf-8"
    )
    monkeypatch.setattr(os_identity, "_build_prop_path", lambda: build_prop)
    assert os_identity.is_android() is True
    assert os_identity.detect_os_details() == "Android 13"


def test_android_version_from_getprop_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Getprop is used when env vars and build.prop are unavailable."""
    monkeypatch.setattr(os_identity.platform, "system", lambda: "Android")
    monkeypatch.setattr(
        os_identity.shutil, "which", lambda _name: "/system/bin/getprop"
    )
    completed = subprocess.CompletedProcess(
        args=["getprop"], returncode=0, stdout="12\n", stderr=""
    )
    with patch.object(os_identity.subprocess, "run", return_value=completed) as run:
        assert os_identity.detect_os_details() == "Android 12"
    assert run.call_args.args[0] == ["getprop", "ro.build.version.release"]


def test_ensure_android_os_details_overrides_linux_on_android(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Termux's 'Linux ...' value is replaced with the Android identity."""
    monkeypatch.setattr(os_identity.platform, "system", lambda: "Linux")
    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    monkeypatch.setenv("ANDROID_VERSION", "14")
    assert os_identity.ensure_android_os_details("Linux 6.1.75") == "Android 14"
    assert os_identity.ensure_android_os_details("Android 13") == "Android 13"
    assert os_identity.ensure_android_os_details(None) == "Android 14"


def test_ensure_os_details_preserves_non_android_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-Android hosts keep supplied details and auto-detect when missing."""
    monkeypatch.setattr(os_identity.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(os_identity.platform, "release", lambda: "24.6.0")
    assert os_identity.ensure_android_os_details("macOS 15") == "macOS 15"
    assert os_identity.ensure_android_os_details(None) == "Darwin 24.6.0"


def test_canonical_os_helpers_detect_host_families(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The canonical helpers map platform.system to the four agent families."""
    cases = [
        ("Windows", "nt", "windows", os_identity.is_windows, True),
        ("Darwin", "posix", "macos", os_identity.is_macos, True),
        ("Linux", "posix", "linux", os_identity.is_linux, True),
    ]
    for system, os_name, family, predicate, expected in cases:
        monkeypatch.setattr(os_identity.platform, "system", lambda s=system: s)
        monkeypatch.setattr(os_identity.os, "name", os_name)
        assert predicate() is expected
        assert os_identity.host_os_family() == family


def test_host_os_family_checks_android_before_linux(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Android reports Linux but resolves to the Android family."""
    monkeypatch.setattr(os_identity.platform, "system", lambda: "Linux")
    monkeypatch.setattr(os_identity.os, "name", "posix")
    monkeypatch.setenv("ANDROID_DATA", "/data")
    assert os_identity.is_linux() is True
    assert os_identity.host_os_family() == "android"


def test_host_os_family_unknown_platform_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown hosts return None so command OS-support checks fail closed."""
    monkeypatch.setattr(os_identity.platform, "system", lambda: "Plan9")
    monkeypatch.setattr(os_identity.os, "name", "posix")
    assert os_identity.is_windows() is False
    assert os_identity.is_macos() is False
    assert os_identity.is_linux() is False
    assert os_identity.host_os_family() is None


def test_device_dna_reports_android_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Device DNA uses the Android-aware OS name and version."""
    monkeypatch.setattr(device_dna, "get_local_ip", lambda: "10.0.0.5")
    monkeypatch.setattr(device_dna, "get_wan_ip", lambda: "203.0.113.8")
    monkeypatch.setattr(device_dna, "get_mac_address", lambda: "aa:bb:cc:dd:ee:ff")
    monkeypatch.setattr(device_dna, "get_connected_peripherals", lambda: {})
    monkeypatch.setattr(os_identity.platform, "system", lambda: "Linux")
    monkeypatch.setenv("ANDROID_VERSION", "14")
    monkeypatch.setenv("ANDROID_DATA", "/data")

    assert device_dna.collect_device_dna() == {
        "local_ip": "10.0.0.5",
        "wan_ip": "203.0.113.8",
        "mac_address": "aa:bb:cc:dd:ee:ff",
        "os_name": "Android",
        "os_version": "14",
        "peripherals": {},
    }


def test_host_info_firmware_uses_android_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Android firmware fallback reports the Android release, not the kernel."""
    host_info.get_firmware_version.cache_clear()
    try:
        monkeypatch.setattr(host_info.platform, "system", lambda: "Linux")
        monkeypatch.setattr(host_info.platform, "version", lambda: "6.1.75-kernel")
        monkeypatch.setenv("ANDROID_DATA", "/data")
        monkeypatch.setenv("ANDROID_VERSION", "14")
        with patch.object(host_info.subprocess, "run") as run:
            assert host_info.get_firmware_version() == "Android 14"
        run.assert_not_called()
    finally:
        host_info.get_firmware_version.cache_clear()


def test_load_agent_config_overrides_non_android_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provisioned Linux os_details is corrected when loaded on Android."""
    import homepot.agent.real_device_agent as rda

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_path = Path(tmpdir) / "agent-config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "backend_url": "http://localhost:8000/api/v1",
                    "device_id": "android-device-001",
                    "api_key": "test-key",
                    "site_id": "site-test-001",
                    "os_details": "Linux 6.1.75",
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("HOMEPOT_AGENT_CONFIG", str(cfg_path))
        monkeypatch.setattr(
            rda, "create_credential_storage", lambda: SimulationStorage()
        )
        monkeypatch.setattr(rda.platform, "system", lambda: "Linux")
        monkeypatch.setenv("TERMUX_VERSION", "0.118")
        monkeypatch.setenv("ANDROID_VERSION", "14")

        config = rda.load_agent_config()

    assert config["os_details"] == "Android 14"


def test_load_agent_config_preserves_android_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An already-Android value from provisioning is not rewritten."""
    import homepot.agent.real_device_agent as rda

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_path = Path(tmpdir) / "agent-config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "backend_url": "http://localhost:8000/api/v1",
                    "device_id": "android-device-001",
                    "api_key": "test-key",
                    "site_id": "site-test-001",
                    "os_details": "Android 13",
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("HOMEPOT_AGENT_CONFIG", str(cfg_path))
        monkeypatch.setattr(
            rda, "create_credential_storage", lambda: SimulationStorage()
        )
        monkeypatch.setattr(rda.platform, "system", lambda: "Linux")
        monkeypatch.setenv("ANDROID_DATA", "/data")
        monkeypatch.setenv("ANDROID_VERSION", "14")

        config = rda.load_agent_config()

    assert config["os_details"] == "Android 13"


def test_bootstrap_agent_overrides_non_android_os_details_on_android(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bootstrap sends an Android identity even if the caller passed Linux."""
    from unittest.mock import AsyncMock, MagicMock

    from homepot.agent import real_device_agent as rda
    from homepot.agent.credential_storage import SimulationStorage

    storage = SimulationStorage()
    sent_payload: dict[str, Any] = {}

    async def _mock_post(url: str, json: Any = None, **kwargs: Any) -> Any:
        nonlocal sent_payload
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        if "/claim" in url:
            sent_payload = json or {}
            mock_resp.json.return_value = {
                "device_id": "android-device-001",
                "api_key": "test-key",
                "site_id": "site-test-001",
            }
        else:
            mock_resp.json.return_value = {"status": "success"}
        return mock_resp

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_path = Path(tmpdir) / "agent-config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "backend_url": "http://localhost:8000",
                    "device_id": "dummy",
                    "site_id": "s-dummy",
                    "api_key": "dummy",
                    "os_details": "Linux 6.1.75",
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("HOMEPOT_AGENT_CONFIG", str(cfg_path))
        monkeypatch.setattr(
            "homepot.agent.identity.get_or_create_device_id",
            lambda: "device-test-android-identity",
        )
        monkeypatch.setattr(rda, "create_credential_storage", lambda: storage)
        monkeypatch.setattr(rda.platform, "system", lambda: "Linux")
        monkeypatch.setenv("TERMUX_VERSION", "0.118")
        monkeypatch.setenv("ANDROID_VERSION", "14")
        monkeypatch.setattr(rda, "get_mac_address", lambda: "aa:bb:cc:dd:ee:ff")
        monkeypatch.setattr(rda, "get_local_ip", lambda: "192.168.1.50")
        monkeypatch.setattr(rda, "get_wan_ip", lambda: "203.0.113.50")
        monkeypatch.setattr(rda, "get_connected_peripherals", lambda: {})
        monkeypatch.setattr(rda, "_firmware_version", lambda: "Android 14")

        with patch.object(rda.httpx, "AsyncClient") as client_cls:
            mock_client = AsyncMock()
            client_cls.return_value.__aenter__.return_value = mock_client
            mock_client.post = _mock_post

            import asyncio

            asyncio.run(
                rda.bootstrap_agent(
                    backend_url="http://localhost:8000",
                    intent_id="intent-android",
                    claim_token="tok-android",
                    os_details="Linux 6.1.75",
                )
            )

    assert sent_payload["os_details"] == "Android 14"
    assert storage.get_metadata("os_details") == "Android 14"
