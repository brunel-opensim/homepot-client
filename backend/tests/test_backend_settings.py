"""Tests for the paging, analytics and AI lookup settings moved into config."""

import os
import sys

from pydantic import ValidationError
import pytest
import yaml

import homepot.config as config_module
from homepot.config import ApiSettings, Settings, resolve_page_limit

current_dir = os.path.dirname(os.path.abspath(__file__))
workspace_root = os.path.abspath(os.path.join(current_dir, "../../"))
if workspace_root not in sys.path:
    sys.path.insert(0, workspace_root)


def _shipped_ai_config():
    path = os.path.join(workspace_root, "ai", "config.yaml")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


@pytest.fixture
def fresh_settings(monkeypatch):
    """Rebuild the settings singleton from env; restore it afterwards."""
    saved = config_module._settings

    def rebuild():
        return config_module.reload_settings()

    yield rebuild
    config_module._settings = saved


# ---------------------------------------------------------------------------
# Paging
# ---------------------------------------------------------------------------


def test_paging_defaults_match_old_literals():
    """Defaults keep the old 50 / 200 behaviour."""
    api = ApiSettings()
    assert api.default_page_size == 50
    assert api.max_page_size == 200


def test_paging_env_override_reaches_settings(monkeypatch):
    """API__* env vars reach Settings().api."""
    monkeypatch.setenv("API__DEFAULT_PAGE_SIZE", "25")
    monkeypatch.setenv("API__MAX_PAGE_SIZE", "100")
    settings = Settings()
    assert settings.api.default_page_size == 25
    assert settings.api.max_page_size == 100


@pytest.mark.parametrize(
    "default,maximum",
    [(500, 100), (0, 200), (50, 0)],
)
def test_paging_rejects_invalid_values(default, maximum):
    """Default must be >= 1 and <= max; max must be >= 1."""
    with pytest.raises(ValidationError):
        ApiSettings(default_page_size=default, max_page_size=maximum)


def test_resolve_page_limit_reads_settings_at_call_time(monkeypatch, fresh_settings):
    """The limit follows reload_settings(), not an import-time snapshot."""
    fresh_settings()
    assert resolve_page_limit(None) == 50
    assert resolve_page_limit(500) == 200
    assert resolve_page_limit(0) == 1
    assert resolve_page_limit(75) == 75

    monkeypatch.setenv("API__DEFAULT_PAGE_SIZE", "10")
    monkeypatch.setenv("API__MAX_PAGE_SIZE", "40")
    fresh_settings()
    assert resolve_page_limit(None) == 10
    assert resolve_page_limit(500) == 40


# ---------------------------------------------------------------------------
# Analytics smart filter
# ---------------------------------------------------------------------------


def test_analytics_defaults_and_env_override(monkeypatch):
    """Smart filter settings keep 300 s / 0.05 and accept env overrides."""
    defaults = Settings()
    assert defaults.analytics_snapshot_interval_seconds == 300
    assert defaults.analytics_change_threshold == 0.05

    monkeypatch.setenv("ANALYTICS_CHANGE_THRESHOLD", "0.2")
    monkeypatch.setenv("ANALYTICS_SNAPSHOT_INTERVAL_SECONDS", "60")
    overridden = Settings()
    assert overridden.analytics_change_threshold == 0.2
    assert overridden.analytics_snapshot_interval_seconds == 60


@pytest.mark.parametrize(
    "name,value",
    [
        ("ANALYTICS_CHANGE_THRESHOLD", "1.5"),
        ("ANALYTICS_CHANGE_THRESHOLD", "-0.1"),
        ("ANALYTICS_SNAPSHOT_INTERVAL_SECONDS", "0"),
    ],
)
def test_analytics_rejects_out_of_range(monkeypatch, name, value):
    """Out-of-range analytics values fail at startup instead of misbehaving."""
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings()


# ---------------------------------------------------------------------------
# AI lookups: ai/config.yaml agent.tool_query_limit, context freshness
# ---------------------------------------------------------------------------


def test_shipped_ai_values_match_code_defaults():
    """ai/config.yaml ships the same values as the code fallbacks."""
    from ai import context_builder, tools

    cfg = _shipped_ai_config()
    assert cfg["agent"]["tool_query_limit"] == 20
    assert cfg["context"]["command_history_fresh_minutes"] == 30
    assert tools.TOOL_QUERY_LIMIT == cfg["agent"]["tool_query_limit"]
    assert (
        context_builder.COMMAND_HISTORY_FRESH_WINDOW_MINUTES
        == cfg["context"]["command_history_fresh_minutes"]
    )


def test_tool_query_limit_reads_ai_config(monkeypatch):
    """_tool_query_limit() follows agent.tool_query_limit and clamps to >= 1."""
    from ai import tools
    import ai.config as ai_config

    monkeypatch.setattr(
        ai_config, "load_ai_config", lambda: {"agent": {"tool_query_limit": 7}}
    )
    assert tools._tool_query_limit() == 7
    monkeypatch.setattr(
        ai_config, "load_ai_config", lambda: {"agent": {"tool_query_limit": -3}}
    )
    assert tools._tool_query_limit() == 1
    monkeypatch.setattr(
        ai_config, "load_ai_config", lambda: {"agent": {"tool_query_limit": "x"}}
    )
    assert tools._tool_query_limit() == 20


def test_fresh_window_reads_ai_config(monkeypatch):
    """_configured_fresh_window_minutes() follows the context section."""
    from ai import context_builder
    import ai.config as ai_config

    monkeypatch.setattr(
        ai_config,
        "load_ai_config",
        lambda: {"context": {"command_history_fresh_minutes": 45}},
    )
    assert context_builder._configured_fresh_window_minutes() == 45
    monkeypatch.setattr(
        ai_config,
        "load_ai_config",
        lambda: {"context": {"command_history_fresh_minutes": -5}},
    )
    assert context_builder._configured_fresh_window_minutes() == 1
