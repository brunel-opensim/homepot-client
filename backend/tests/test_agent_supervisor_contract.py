"""Guard agent, supervisor, and Electron marker/exit-code contracts.

The device agent (Python) and the Electron supervisor (TypeScript) coordinate
``update_app``/``rollback_app``/unpair/restart through reserved stdout markers
and exit codes. Those literals are duplicated in
``backend/src/homepot/agent/utils/command_poller.py`` and the Electron
supervisor modules under ``user_app/electron/``, with only comments tying them
together. The POSIX and Windows service supervisors also share heartbeat,
shutdown-grace, and unpair constants. This test reads each source and fails
loudly if any side drifts.
"""

import ast
import os
import re
from typing import Dict

from homepot.agent.utils import service_supervisor
from homepot.agent.utils.command_poller import (
    RESTART_AGENT_EXIT_CODE,
    ROLLBACK_APP_MARKER,
    UNPAIRED_EXIT_CODE,
    UNPAIRED_MARKER,
    UPDATE_APP_MARKER,
)

_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
_WORKSPACE_ROOT = os.path.abspath(os.path.join(_CURRENT_DIR, "..", ".."))
_ELECTRON_DIR = os.path.join(_WORKSPACE_ROOT, "user_app", "electron")
_FROZEN_SERVICE_WRAPPER = os.path.join(
    _WORKSPACE_ROOT, "backend", "utils", "homepot_agent_service_frozen.py"
)


def _read_electron_sources() -> str:
    chunks = []
    for name in sorted(os.listdir(_ELECTRON_DIR)):
        if not name.endswith(".ts"):
            continue
        with open(os.path.join(_ELECTRON_DIR, name), encoding="utf-8") as fh:
            chunks.append(fh.read())
    return "\n".join(chunks)


def _ts_string_constant(source: str, name: str) -> str:
    """Extract a ``const NAME = '...'`` string literal from the TS source."""
    match = re.search(rf"const {name} = '([^']+)'", source)
    assert match, f"{name} not found in {_ELECTRON_DIR}"
    return match.group(1)


def _ts_int_constant(source: str, name: str) -> int:
    """Extract a ``const NAME = <int>`` literal from the TS source."""
    match = re.search(rf"const {name} = ([\d_]+)", source)
    assert match, f"{name} not found in {_ELECTRON_DIR}"
    return int(match.group(1).replace("_", ""))


def _frozen_wrapper_module_constants() -> Dict[str, object]:
    """Read module-level literals without importing pywin32 on non-Windows."""
    with open(_FROZEN_SERVICE_WRAPPER, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=_FROZEN_SERVICE_WRAPPER)
    constants: Dict[str, object] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        try:
            constants[target.id] = ast.literal_eval(node.value)
        except (ValueError, SyntaxError):
            continue
    return constants


def test_supervisor_markers_match_agent():
    """Every stdout marker literal in the Electron source matches Python."""
    source = _read_electron_sources()
    assert _ts_string_constant(source, "UPDATE_APP_MARKER") == UPDATE_APP_MARKER
    assert _ts_string_constant(source, "ROLLBACK_APP_MARKER") == ROLLBACK_APP_MARKER
    assert _ts_string_constant(source, "UNPAIRED_MARKER") == UNPAIRED_MARKER


def test_supervisor_exit_codes_match_agent():
    """Every reserved exit code in the Electron source matches Python."""
    source = _read_electron_sources()
    assert (
        _ts_int_constant(source, "RESTART_AGENT_EXIT_CODE") == RESTART_AGENT_EXIT_CODE
    )
    assert _ts_int_constant(source, "UNPAIRED_EXIT_CODE") == UNPAIRED_EXIT_CODE


def test_service_supervisors_share_lifecycle_constants():
    """POSIX and Windows supervisors must keep the same lifecycle constants."""
    windows = _frozen_wrapper_module_constants()
    assert service_supervisor._HEARTBEAT_MARKER == windows["_HEARTBEAT_MARKER"]
    assert service_supervisor._HEARTBEAT_TIMEOUT_S == windows["_HEARTBEAT_TIMEOUT_S"]
    assert service_supervisor._UNPAIRED_EXIT_CODE == windows["_UNPAIRED_EXIT_CODE"]
    assert service_supervisor._UNPAIRED_EXIT_CODE == UNPAIRED_EXIT_CODE
    assert service_supervisor._SHUTDOWN_GRACE_S == windows["_SHUTDOWN_GRACE_S"]


def test_supervisor_liveness_constants_match_electron():
    """Supervisor heartbeat and hang settings match the Electron supervisor."""
    source = _read_electron_sources()
    assert (
        _ts_string_constant(source, "AGENT_ALIVE_MARKER")
        == service_supervisor._HEARTBEAT_MARKER
    )
    assert (
        _ts_int_constant(source, "AGENT_HANG_TIMEOUT_MS")
        == service_supervisor._HEARTBEAT_TIMEOUT_S * 1000
    )
