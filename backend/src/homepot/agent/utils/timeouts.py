"""Timeouts used by the device agent, in one place.

The agent runs many short OS commands (PowerShell, netsh, systemctl, ...) and
a few HTTP calls to the backend. Their timeouts used to be typed inline at
each call. They now come from ``timeouts`` in ``agent-config.json``; the
values below are the defaults and match the old inline numbers, so nothing
changes unless the config is edited.

``configure_timeouts`` is called once when the agent config is loaded
(``real_device_agent.load_agent_config``). Modules that run outside the agent
process (for example the elevation helper) simply use the defaults.
"""

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUTS: Dict[str, float] = {
    # OS commands run with subprocess
    "command_seconds": 10.0,  # quick queries (netsh, systemctl, reg, ...)
    "powershell_seconds": 15.0,  # PowerShell scripts that load modules
    "command_medium_seconds": 30.0,  # run_command/run_script default
    "command_long_seconds": 60.0,  # package queries, service restarts
    "command_very_long_seconds": 120.0,  # app updates, winget installs
    "install_seconds": 300.0,  # install/update when the request sets none
    "max_command_seconds": 300.0,  # cap on any timeout_seconds in a request
    "process_exit_seconds": 5.0,  # wait for a stopped process to exit
    # HTTP calls to the backend and public services
    "http_quick_seconds": 5.0,  # permissions poll, public IP lookup
    "http_seconds": 10.0,  # heartbeat-style calls, event reports
    "http_long_seconds": 30.0,  # claim and device DNA upload
    "http_upload_seconds": 120.0,  # support bundle upload
}

# Sanity bound: a mistyped value (e.g. 60000) must not hang a command for hours.
MAX_TIMEOUT_SECONDS = 3600.0

_active: Dict[str, float] = dict(DEFAULT_TIMEOUTS)


def configure_timeouts(overrides: Optional[Dict[str, Any]] = None) -> Dict[str, float]:
    """Merge valid ``overrides`` over the defaults and make them active.

    Only known keys are used. Unknown keys, non-numbers, values <= 0 and
    values above ``MAX_TIMEOUT_SECONDS`` are ignored with a warning, so a typo
    cannot silently leave the real key at its default.
    """
    global _active  # noqa: PLW0603
    merged = dict(DEFAULT_TIMEOUTS)
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if key not in DEFAULT_TIMEOUTS:
                logger.warning("Unknown agent timeout %r ignored", key)
                continue
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not 0 < value <= MAX_TIMEOUT_SECONDS
            ):
                logger.warning(
                    "Agent timeout %s=%r ignored (must be a number between 0 and "
                    "%s); using %s",
                    key,
                    value,
                    MAX_TIMEOUT_SECONDS,
                    DEFAULT_TIMEOUTS[key],
                )
                continue
            merged[key] = float(value)
    _active = merged
    return dict(merged)


def agent_timeout(name: str) -> float:
    """Return the active timeout ``name`` in seconds."""
    value = _active.get(name)
    if value is None:
        logger.warning("Unknown agent timeout %r; using 30 seconds", name)
        return 30.0
    return value
