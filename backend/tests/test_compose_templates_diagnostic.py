"""Tests for the Compose Command templates, focused on the diagnostic probe.

The Compose page sends these templates as fixed actions (``run_command``,
``run_script``, ...), so a template that names the wrong action, permission, or
payload field is rejected by the device agent at execution time rather than at
compose time. These tests pin the contract for the Windows agent-service probe.
"""

import json
from typing import Any, Dict

import pytest

from homepot.agent.utils.command_poller import (
    REQUIRED_PERMISSION,
    should_route_command_to_ipc,
)
from homepot.app.ai_ops.compose_templates import (
    COMPOSE_TEMPLATES,
    DIAGNOSE_AGENT_SERVICE_SCRIPT,
)

TEMPLATE_KEY = "DIAGNOSE_AGENT_SERVICE"


@pytest.fixture(name="template")
def template_fixture() -> Dict[str, Any]:
    """Return the diagnostic template from the shared registry."""
    assert TEMPLATE_KEY in COMPOSE_TEMPLATES
    return COMPOSE_TEMPLATES[TEMPLATE_KEY]


def test_every_template_has_the_fields_the_dashboard_renders() -> None:
    """Each preset needs the fields PushReview reads to render and queue it."""
    required = {
        "label",
        "action",
        "group",
        "permission",
        "permissionByOS",
        "supportedOs",
        "defaultData",
        "description",
    }
    for key, template in COMPOSE_TEMPLATES.items():
        assert required <= set(template), f"{key} is missing {required - set(template)}"
        assert isinstance(template["defaultData"], dict)
        assert isinstance(template["supportedOs"], list)
        assert isinstance(template["permissionByOS"], dict)
        if "defaultDataByOS" in template:
            assert isinstance(template["defaultDataByOS"], dict)
        if "descriptionByOS" in template:
            assert isinstance(template["descriptionByOS"], dict)


def test_diagnostic_template_uses_run_script_and_root_access(
    template: Dict[str, Any],
) -> None:
    """The probe is a multi-line script, so it must use the script action."""
    assert template["action"] == "run_script"
    assert template["permission"] == "root_access"
    # Drift here means the Compose page gates on one grant while the agent
    # enforces another, and the command fails with "access not granted".
    assert template["permission"] == REQUIRED_PERMISSION["run_script"]


def test_diagnostic_payload_uses_the_script_field(template: Dict[str, Any]) -> None:
    """``run_script`` reads ``script``; a ``command`` field would be rejected."""
    data = template["defaultData"]

    assert set(data) == {"script", "timeout_seconds"}
    assert data["script"] == DIAGNOSE_AGENT_SERVICE_SCRIPT
    assert data["timeout_seconds"] == 300


def test_diagnostic_script_probes_the_boot_time_service(
    template: Dict[str, Any],
) -> None:
    """The script must answer both failure modes: not installed, not starting."""
    script = template["defaultData"]["script"]

    assert script.count("\n") >= 8, "the probe is expected to be a multi-line script"
    for probe in (
        "HomepotAgent",
        "sc.exe qc",
        "StartMode",
        "agent-service.json",
        "HOMEPOT-Elevation",
        "app-events.json",
        "Service Control Manager",
    ):
        assert probe in script, f"probe {probe!r} is missing from the script"


def test_diagnostic_script_survives_the_json_round_trip(
    template: Dict[str, Any],
) -> None:
    """The dashboard edits and queues this payload as JSON text.

    Newlines are the whole point: a flattened script reaches PowerShell as one
    statement and fails to parse. Encoding and decoding must not touch them.
    """
    payload = {"action": "run_script", "data": template["defaultData"]}
    restored = json.loads(json.dumps(payload))

    assert restored == payload
    assert (
        restored["data"]["script"].splitlines()
        == DIAGNOSE_AGENT_SERVICE_SCRIPT.splitlines()
    )
    assert "\n" in restored["data"]["script"]


def test_diagnostic_script_is_plain_ascii(template: Dict[str, Any]) -> None:
    """No emoji or glyph markers, per the repository convention."""
    assert DIAGNOSE_AGENT_SERVICE_SCRIPT.isascii()


def test_diagnostic_runs_on_the_service_agent_not_the_app() -> None:
    """In service mode the SYSTEM agent must execute this itself.

    Routing it to the app would make the probe unusable in the exact situation
    it exists for: a device sitting at the lock screen with no User App running.
    """
    assert should_route_command_to_ipc("run_script", "app") is False
