"""Tests for the agent bootstrap flow (claim enrolment intent + DNA registration)."""

import json
from pathlib import Path
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homepot.agent.credential_storage import SimulationStorage
from homepot.agent.real_device_agent import load_agent_config


def test_load_agent_config_electron_shape(monkeypatch) -> None:
    """The config file the User App's Electron main writes loads correctly."""
    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_path = Path(tmpdir) / "agent-config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "backend_url": "http://localhost:8000/api/v1",
                    "device_id": "device-test-mac-001",
                    "api_key": "mM2fake",
                    "site_id": "site-it-demo1",
                    "device_name": "My Mac",
                    "device_type": "pos_terminal",
                    "os_details": "darwin",
                    "heartbeat_interval_seconds": 30,
                    "telemetry_interval_seconds": 30,
                    "command_poll_interval_seconds": 15,
                    "retry_flush_interval_seconds": 60,
                    "ipc_enabled": False,
                    "watchdog_enabled": True,
                    "watchdog_interval_seconds": 10,
                    "shutdown_timeout_seconds": 30,
                    "log_level": "INFO",
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("HOMEPOT_AGENT_CONFIG", str(cfg_path))
        config = load_agent_config()
        assert config["device_id"] == "device-test-mac-001"
        assert config["api_key"] == "mM2fake"
        assert config["backend_url"] == "http://localhost:8000/api/v1"
        assert config["command_poll_interval_seconds"] == 15


def test_load_agent_config_prefers_machine_config_without_env(monkeypatch) -> None:
    """When HOMEPOT_AGENT_CONFIG is unset, the machine-wide config is preferred."""
    import homepot.agent.real_device_agent as rda

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg = Path(tmpdir) / "agent-config.json"
        cfg.write_text(
            json.dumps(
                {
                    "backend_url": "http://localhost:8000/api/v1",
                    "device_id": "machine-device-001",
                    "api_key": "machine-key",
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(rda, "_windows_machine_config_path", lambda: cfg)
        monkeypatch.delenv("HOMEPOT_AGENT_CONFIG", raising=False)
        config = rda.load_agent_config()
        assert config["device_id"] == "machine-device-001"
        assert config["api_key"] == "machine-key"


@pytest.fixture
def mock_identity(monkeypatch):
    """Return a fixed device identity without touching the filesystem."""
    monkeypatch.setattr(
        "homepot.agent.identity.get_or_create_device_id",
        lambda: "device-test-bootstrap-identity",
    )


@pytest.fixture
def mock_mac(monkeypatch):
    """Return a fixed MAC address so DNA payload is deterministic."""
    monkeypatch.setattr(
        "homepot.agent.utils.device_dna.get_mac_address",
        lambda: "aa:bb:cc:dd:ee:ff",
    )


@pytest.fixture
def mock_ip(monkeypatch):
    """Return fixed IP addresses so DNA payload is deterministic."""
    monkeypatch.setattr(
        "homepot.agent.utils.device_dna.get_local_ip",
        lambda: "192.168.1.99",
    )
    monkeypatch.setattr(
        "homepot.agent.utils.device_dna.get_wan_ip",
        lambda: "203.0.113.99",
    )


@pytest.fixture
def mock_peripherals(monkeypatch):
    """Return an empty peripherals dict."""
    monkeypatch.setattr(
        "homepot.agent.utils.real_device_discovery.get_connected_peripherals",
        lambda: {},
    )


@pytest.fixture
def cred_storage():
    """Provide a clean SimulationStorage for each test."""
    return SimulationStorage()


@pytest.fixture(autouse=True)
def patch_credential_storage(cred_storage, monkeypatch):
    """Replace the storage factory so bootstrap_agent uses our test storage."""
    monkeypatch.setattr(
        "homepot.agent.real_device_agent.create_credential_storage",
        lambda: cred_storage,
    )


@pytest.fixture
def agent_config_file(monkeypatch):
    """Point load_agent_config at a minimal temp config."""
    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_path = Path(tmpdir) / "agent-config.json"
        cfg_path.write_text(
            '{"backend_url": "http://localhost:8000", "device_id": "dummy", '
            '"site_id": "s-dummy", "api_key": "dummy", '
            '"device_name": "Test", "device_type": "pos_terminal", '
            '"os_details": "Linux"}',
            encoding="utf-8",
        )
        monkeypatch.setenv("HOMEPOT_AGENT_CONFIG", str(cfg_path))
        yield


async def test_bootstrap_agent_success(
    mock_identity, mock_mac, mock_ip, mock_peripherals, cred_storage, agent_config_file
):
    """Happy path: claim endpoint returns credentials and DNA is registered."""
    claim_response = {
        "status": "success",
        "message": "Device claimed successfully",
        "device_id": "pos-terminal-a1b2c3d4",
        "api_key": "test-api-key-12345",
        "site_id": "site-test-001",
        "epoch_id": "epoch-001",
    }

    dna_response = {
        "status": "success",
        "data": {"device_id": "pos-terminal-a1b2c3d4", "created": True},
    }

    async def _mock_post(url, **kwargs):
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        if "/enrolment-intents/" in url and "/claim" in url:
            mock_resp.json.return_value = claim_response
        elif "/device-dna" in url:
            mock_resp.json.return_value = dna_response
        else:
            mock_resp.status_code = 404
        return mock_resp

    with patch("homepot.agent.real_device_agent.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client_cls.return_value.__aenter__.return_value = mock_client
        mock_client.post = _mock_post

        from homepot.agent.real_device_agent import bootstrap_agent

        config = await bootstrap_agent(
            backend_url="http://test-backend:8000",
            intent_id="intent-abc-123",
            claim_token="tok-secret-999",
            device_name="Test POS",
            device_type="pos_terminal",
            os_details="TestOS 1.0",
        )

    assert config["device_id"] == "pos-terminal-a1b2c3d4"
    assert config["site_id"] == "site-test-001"
    assert config["api_key"] == "test-api-key-12345"
    assert config["device_name"] == "Test POS"

    assert cred_storage.get_device_id() == "pos-terminal-a1b2c3d4"
    assert cred_storage.get_api_key() == "test-api-key-12345"
    assert cred_storage.get_backend_url() == "http://test-backend:8000"
    assert cred_storage.get_metadata("site_id") == "site-test-001"
    assert cred_storage.get_metadata("device_name") == "Test POS"
    assert cred_storage.get_metadata("device_type") == "pos_terminal"
    assert cred_storage.get_metadata("os_details") == "TestOS 1.0"


async def test_bootstrap_agent_claim_fails(
    mock_identity, cred_storage, agent_config_file
):
    """When the claim endpoint returns an error, bootstrap_agent should raise."""

    async def _mock_post(url, **kwargs):
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock(
            side_effect=Exception("401 Unauthorized")
        )
        mock_resp.status_code = 401
        return mock_resp

    with patch("homepot.agent.real_device_agent.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client_cls.return_value.__aenter__.return_value = mock_client
        mock_client.post = _mock_post

        from homepot.agent.real_device_agent import bootstrap_agent

        with pytest.raises(Exception, match="401 Unauthorized"):
            await bootstrap_agent(
                backend_url="http://test-backend:8000",
                intent_id="intent-bad",
                claim_token="tok-bad",
            )

    assert cred_storage.is_provisioned() is False


async def test_bootstrap_agent_passes_expected_identity(
    mock_identity, mock_mac, mock_ip, mock_peripherals, cred_storage, agent_config_file
):
    """expected_device_identity is forwarded in the claim payload."""
    sent_payload = {}

    async def _mock_post(url, json=None, **kwargs):
        nonlocal sent_payload
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        if "/claim" in url:
            sent_payload = json or {}
            mock_resp.json.return_value = {
                "device_id": "d-1234",
                "api_key": "ak-5678",
                "site_id": "s-999",
            }
        elif "/device-dna" in url:
            mock_resp.json.return_value = {"status": "success"}
        return mock_resp

    with patch("homepot.agent.real_device_agent.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client_cls.return_value.__aenter__.return_value = mock_client
        mock_client.post = _mock_post

        from homepot.agent.real_device_agent import bootstrap_agent

        await bootstrap_agent(
            backend_url="http://localhost:8000",
            intent_id="intent-ei-1",
            claim_token="tok-ei-1",
            expected_device_identity="SN-ABCDEF",
        )

    assert sent_payload.get("expected_device_identity") == "SN-ABCDEF"


async def test_bootstrap_agent_auto_detects_os_details(
    mock_identity,
    cred_storage,
    agent_config_file,
):
    """When os_details is not provided, it is auto-detected from the platform."""
    sent_payload = {}

    async def _mock_post(url, json=None, **kwargs):
        nonlocal sent_payload
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        if "/claim" in url:
            sent_payload = json or {}
            mock_resp.json.return_value = {
                "device_id": "d-auto-os",
                "api_key": "ak-auto-os",
                "site_id": "s-auto-os",
            }
        elif "/device-dna" in url:
            mock_resp.json.return_value = {"status": "success"}
        return mock_resp

    with patch("homepot.agent.real_device_agent.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client_cls.return_value.__aenter__.return_value = mock_client
        mock_client.post = _mock_post

        from homepot.agent.real_device_agent import bootstrap_agent

        await bootstrap_agent(
            backend_url="http://localhost:8000",
            intent_id="intent-auto-os",
            claim_token="tok-auto-os",
        )

    assert sent_payload.get("os_details") is not None
    assert len(sent_payload["os_details"]) > 0


async def test_bootstrap_agent_windows_credential_storage(
    mock_identity,
    mock_mac,
    mock_ip,
    mock_peripherals,
    agent_config_file,
):
    """On Windows, bootstrap persists credentials via WindowsFileStorage."""
    claim_response = {
        "device_id": "win-device-001",
        "api_key": "win-api-key-999",
        "site_id": "site-win-001",
        "epoch_id": "epoch-win-001",
    }

    async def _mock_post(url, **kwargs):
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = claim_response
        return mock_resp

    from homepot.agent.credential_storage import WindowsFileStorage

    with tempfile.TemporaryDirectory() as tmpdir:
        storage_path = Path(tmpdir) / "Homepot" / "credentials"
        win_storage = WindowsFileStorage(file_path=storage_path)

        with patch("sys.platform", "win32"):
            with patch(
                "homepot.agent.real_device_agent.httpx.AsyncClient"
            ) as mock_client_cls:
                mock_client = AsyncMock()
                mock_client_cls.return_value.__aenter__.return_value = mock_client
                mock_client.post = _mock_post

                with patch(
                    "homepot.agent.real_device_agent.create_credential_storage",
                    return_value=win_storage,
                ):
                    from homepot.agent.real_device_agent import bootstrap_agent

                    config = await bootstrap_agent(
                        backend_url="http://win-backend:8000",
                        intent_id="intent-win-001",
                        claim_token="tok-win-001",
                        device_name="Windows POS",
                        device_type="pos_terminal",
                        os_details="Windows 11 Pro",
                    )

        assert config["device_id"] == "win-device-001"
        assert config["site_id"] == "site-win-001"

        assert win_storage.get_device_id() == "win-device-001"
        assert win_storage.get_api_key() == "win-api-key-999"
        assert win_storage.get_backend_url() == "http://win-backend:8000"
        assert win_storage.get_metadata("site_id") == "site-win-001"
        assert win_storage.get_metadata("device_name") == "Windows POS"
        assert storage_path.exists()


def test_load_agent_config_defaults_non_windows_homepot_logs(monkeypatch) -> None:
    """Linux/macOS default the agent log and submission log under ~/Homepot."""
    import homepot.agent.real_device_agent as rda

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_path = Path(tmpdir) / "agent-config.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "backend_url": "http://localhost:8000",
                    "device_id": "device-linux-001",
                    "api_key": "test-key",
                    "os_details": "Linux 6.8.0",
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("HOMEPOT_AGENT_CONFIG", str(cfg_path))
        monkeypatch.delenv("HOMEPOT_BACKEND_URL", raising=False)
        monkeypatch.setattr(rda.sys, "platform", "linux")
        monkeypatch.setattr(
            rda, "create_credential_storage", lambda: SimulationStorage()
        )
        config = rda.load_agent_config()

    expected_dir = Path.home() / "Homepot"
    assert config["log_file"] == str(expected_dir / "logs" / "agent.log")
    assert config["submission_log_path"] == str(expected_dir / "submissions.jsonl")
