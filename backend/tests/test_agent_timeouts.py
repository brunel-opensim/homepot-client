"""Tests for the device agent ``timeouts`` block in agent-config.json."""

import json
import logging
from pathlib import Path
import subprocess  # noqa: S404  (tests patch subprocess.run)
from types import SimpleNamespace
from typing import Any, Dict

import pytest

from homepot.agent import real_device_agent
from homepot.agent.utils import command_poller, timeouts

AGENT_CONFIG_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "homepot"
    / "agent"
    / "agent-config.json"
)


@pytest.fixture(autouse=True)
def reset_timeouts():
    """Every test starts and ends with the code defaults."""
    timeouts.configure_timeouts(None)
    yield
    timeouts.configure_timeouts(None)


def test_shipped_agent_config_matches_defaults():
    """agent-config.json lists exactly the code defaults."""
    cfg = json.loads(AGENT_CONFIG_PATH.read_text(encoding="utf-8"))
    shipped = {k: float(v) for k, v in cfg["timeouts"].items()}
    assert shipped == timeouts.DEFAULT_TIMEOUTS


def test_configure_timeouts_overrides_and_ignores_bad_values(caplog):
    """Valid numbers win; negative, non-numeric and too-large values do not."""
    with caplog.at_level(logging.WARNING, logger="homepot.agent.utils.timeouts"):
        timeouts.configure_timeouts(
            {
                "command_seconds": 25,
                "http_seconds": -1,
                "http_long_seconds": "slow",
                "command_long_seconds": 60000,
            }
        )
    assert timeouts.agent_timeout("command_seconds") == 25.0
    assert timeouts.agent_timeout("http_seconds") == 10.0
    assert timeouts.agent_timeout("http_long_seconds") == 30.0
    assert timeouts.agent_timeout("command_long_seconds") == 60.0
    assert caplog.text.count("ignored") == 3


def test_unknown_timeout_key_is_ignored_with_warning(caplog):
    """A typo is reported and never stored; the real key keeps its default."""
    with caplog.at_level(logging.WARNING, logger="homepot.agent.utils.timeouts"):
        active = timeouts.configure_timeouts({"http_second": 99})
    assert "http_second" not in active
    assert timeouts.agent_timeout("http_seconds") == 10.0
    assert "Unknown agent timeout 'http_second'" in caplog.text


def test_agent_timeout_unknown_name_falls_back(caplog):
    """An unknown name logs a warning instead of raising KeyError."""
    with caplog.at_level(logging.WARNING, logger="homepot.agent.utils.timeouts"):
        assert timeouts.agent_timeout("no_such_timeout") == 30.0
    assert "no_such_timeout" in caplog.text


def test_load_agent_config_applies_timeouts(tmp_path, monkeypatch):
    """Loading agent-config.json makes its timeouts block active."""
    cfg = json.loads(AGENT_CONFIG_PATH.read_text(encoding="utf-8"))
    cfg["timeouts"]["http_seconds"] = 42
    cfg["timeouts"]["install_seconds"] = 600
    cfg["timeouts"]["max_command_seconds"] = 900
    path = tmp_path / "agent-config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setenv("HOMEPOT_AGENT_CONFIG", str(path))
    monkeypatch.delenv("HOMEPOT_BACKEND_URL", raising=False)
    monkeypatch.setattr(
        real_device_agent,
        "create_credential_storage",
        lambda: SimpleNamespace(is_provisioned=lambda: False),
    )

    real_device_agent.load_agent_config()

    assert timeouts.agent_timeout("http_seconds") == 42.0
    assert timeouts.agent_timeout("install_seconds") == 600.0
    assert command_poller._max_command_timeout() == 900


def _capture_run_timeout(monkeypatch) -> Dict[str, Any]:
    seen: Dict[str, Any] = {}

    def fake_run(argv, **kwargs):
        seen["timeout"] = kwargs.get("timeout")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(command_poller.subprocess, "run", fake_run)
    return seen


def test_request_without_timeout_uses_configured_default(monkeypatch):
    """A normal request (no timeout_seconds) uses command_medium_seconds."""
    seen = _capture_run_timeout(monkeypatch)
    timeouts.configure_timeouts({"command_medium_seconds": 45})
    command_poller._run_command_unprivileged({"command": "echo hi"})
    assert seen["timeout"] == 45


def test_request_timeout_is_capped_by_max_command_seconds(monkeypatch):
    """timeout_seconds in a request is capped by max_command_seconds."""
    seen = _capture_run_timeout(monkeypatch)
    command_poller._run_command_unprivileged(
        {"command": "echo hi", "timeout_seconds": 1000}
    )
    assert seen["timeout"] == 300
    timeouts.configure_timeouts({"max_command_seconds": 900})
    command_poller._run_command_unprivileged(
        {"command": "echo hi", "timeout_seconds": 1000}
    )
    assert seen["timeout"] == 900
