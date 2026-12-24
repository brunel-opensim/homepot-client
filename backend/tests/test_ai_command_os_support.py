"""Tests for AI proposal, policy, and prompt OS awareness."""

import asyncio
from datetime import datetime, timezone
import json
import os
import sys
import tempfile
from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, MagicMock, patch

current_dir = os.path.dirname(os.path.abspath(__file__))
workspace_root = os.path.abspath(os.path.join(current_dir, "../../"))
if workspace_root not in sys.path:
    sys.path.insert(0, workspace_root)

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from ai.actions import (  # noqa: E402
    ACTION_REGISTRY,
    ActionProposal,
    device_os_support_error,
    validate_proposal,
)
from ai.agent import run_agent  # noqa: E402
from ai.system_knowledge import SystemKnowledge  # noqa: E402
from ai.tools import (  # noqa: E402
    get_tool_focus_device_os,
    list_compose_templates,
    propose_device_action,
    propose_fleet_action,
    reset_tool_focus_device_os,
    reset_tool_proposal_sink,
    reset_tool_template_grounding,
    set_tool_focus_device_os,
    set_tool_proposal_sink,
    set_tool_template_grounding,
)
from homepot.agent.utils.command_support import COMMAND_OS_SUPPORT  # noqa: E402
from homepot.app.ai_ops.policy import evaluate_plan, evaluate_step  # noqa: E402
from homepot.app.repositories.ai_action_repository import (  # noqa: E402
    AIActionRepository,
)
from homepot.config import reload_settings  # noqa: E402
import homepot.database  # noqa: E402
from homepot.models import Base, Device, Site  # noqa: E402


@pytest.fixture(autouse=True)
def mock_db_url(monkeypatch):
    """Use a temporary file database for these tests."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    db_url = f"sqlite:///{path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DATABASE__URL", db_url)
    reload_settings()

    if homepot.database._db_service is not None:
        try:
            asyncio.run(homepot.database._db_service.close())
        except Exception:
            pass
        homepot.database._db_service = None

    engine = create_engine(
        db_url, connect_args={"check_same_thread": False}, pool_pre_ping=True
    )
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(homepot.database, "sync_engine", engine)
    monkeypatch.setattr(homepot.database, "SessionLocal", sessionmaker(bind=engine))
    yield
    if homepot.database._db_service is not None:
        try:
            asyncio.run(homepot.database._db_service.close())
        except Exception:
            pass
        homepot.database._db_service = None
    engine.dispose()
    if os.path.exists(path):
        try:
            os.unlink(path)
        except OSError:
            pass


@pytest.fixture(autouse=True)
def reset_template_grounding():
    """Keep template-grounding state from leaking between tests."""
    token = set_tool_template_grounding(False)
    yield
    reset_tool_template_grounding(token)


def _seed_device(
    db: Any,
    *,
    device_id: str = "LIN-001",
    os_details: Optional[str] = "Ubuntu 24.04",
    permissions: Optional[Dict[str, bool]] = None,
) -> Device:
    """Create a site and an online active device for AI OS tests."""
    site = Site(site_id="site-os", name="OS Site", location="Lab")
    db.add(site)
    db.commit()
    db.refresh(site)
    device = Device(
        device_id=device_id,
        name=device_id,
        device_type="pos_terminal",
        site_id=site.id,
        lifecycle_state="active",
        status="online",
        last_heartbeat_at=datetime.now(timezone.utc),
        os_details=os_details,
        device_permissions=(
            permissions
            if permissions is not None
            else {"root_access": True, "manage_access": True}
        ),
    )
    db.add(device)
    db.commit()
    db.refresh(device)
    return device


def _make_plan(
    db: Any,
    device_id: str,
    *,
    action: str = "restart",
    params: Optional[Dict[str, Any]] = None,
):
    """Create an approved single-step plan for policy evaluation."""
    proposals = [
        ActionProposal(action, device_id, params or {}, "why", "T2", True),
    ]
    return AIActionRepository(db).create_plan(
        proposals,
        risk_tier="T2",
        reversible=True,
        created_by="ai@test.local",
        status="approved",
    )


def test_action_metadata_derives_os_support_from_canonical_matrix() -> None:
    """Each AI action spec exposes the same OS support as the matrix."""
    for name, spec in ACTION_REGISTRY.items():
        assert spec.supported_os == tuple(
            sorted(COMMAND_OS_SUPPORT[spec.command_type])
        ), name
    assert ACTION_REGISTRY["install_program"].supported_os == ("windows",)
    assert ACTION_REGISTRY["restart_service"].supported_os == (
        "linux",
        "macos",
        "windows",
    )


def test_validate_proposal_rejects_action_unsupported_on_os() -> None:
    """Proposal validation can reject action/OS mismatches explicitly."""
    spec, error = validate_proposal(
        "install_program",
        "LIN-001",
        {"package": "Notepad++.Notepad++"},
        os_family="linux",
    )
    assert spec is None
    assert error is not None
    assert "not supported on Linux" in error
    assert "Windows" in error

    spec, error = validate_proposal(
        "install_program",
        "WIN-001",
        {"package": "Notepad++.Notepad++"},
        os_family="windows",
    )
    assert error is None
    assert spec is not None and spec.name == "install_program"


def test_device_os_support_error_preserves_missing_os_and_fails_closed_unknown() -> (
    None
):
    """Missing OS is legacy-compatible; an explicit unknown OS fails closed."""
    assert device_os_support_error("install_program", None) is None
    assert device_os_support_error("install_program", "   ") is None
    unknown = device_os_support_error("health_check", "Plan9 1.0")
    assert unknown is not None
    assert "Plan9 1.0" in unknown
    assert "not recognised" in unknown


def test_list_compose_templates_filters_by_focus_os() -> None:
    """The template tool shows only templates supported on the focus OS."""
    token = set_tool_focus_device_os("linux")
    try:
        compact = list_compose_templates()
        assert "FOCUS DEVICE OS: Linux" in compact
        assert "- RUN_COMMAND:" in compact
        assert "- HEALTH_CHECK:" in compact
        assert "- BOOTSTRAP_WINGET:" not in compact
        assert "- INSTALL_PROGRAM:" not in compact
        assert "- SET_WIFI_POLICY:" not in compact
        assert "OS: Windows, macOS, Linux" in compact

        detailed = list_compose_templates("update_config")
        assert "APPLY_CONFIG" in detailed

        unsupported = list_compose_templates("install_program")
        assert "No Compose Command template" in unsupported
        assert "Linux" in unsupported
    finally:
        reset_tool_focus_device_os(token)

    assert "- BOOTSTRAP_WINGET:" in list_compose_templates()


def test_list_compose_templates_android_view_uses_manage_access() -> None:
    """Android filtering hides desktop-only commands and keeps Manage mapping."""
    token = set_tool_focus_device_os("android")
    try:
        compact = list_compose_templates()
        assert "FOCUS DEVICE OS: Android" in compact
        assert "- UPDATE_APP:" in compact
        assert "- RUN_COMMAND:" not in compact
        assert "- TAIL_SYSTEM_LOG:" not in compact
        assert "- BOOTSTRAP_WINGET:" not in compact

        payload = json.loads(list_compose_templates("update_app"))
        assert payload["UPDATE_APP"]["permissionByOS"]["android"] == "manage_access"
    finally:
        reset_tool_focus_device_os(token)


def test_list_compose_templates_ios_fails_closed() -> None:
    """The iOS platform is inventory-only, so no templates are offered for it."""
    token = set_tool_focus_device_os("ios")
    try:
        result = list_compose_templates()
        assert "No Compose Command templates are supported on iOS" in result
    finally:
        reset_tool_focus_device_os(token)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("os_details", "action", "params", "expected_os"),
    [
        (
            "Ubuntu 24.04",
            "install_program",
            {"package": "Notepad++.Notepad++"},
            "Linux",
        ),
        ("Android 14", "run_command", {"command": "id"}, "Android"),
        (
            "macOS 14",
            "set_wifi_policy",
            {"mode": "blocklist", "networks": ["x"]},
            "macOS",
        ),
    ],
)
async def test_propose_device_action_rejects_os_mismatch(
    os_details: str,
    action: str,
    params: Dict[str, Any],
    expected_os: str,
) -> None:
    """The proposal tool refuses actions unsupported on the target OS."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details=os_details)
    finally:
        db.close()

    sink = []
    token = set_tool_proposal_sink(sink)
    try:
        result = await propose_device_action(
            action,
            "LIN-001",
            "test OS support",
            params=json.dumps(params),
        )
    finally:
        reset_tool_proposal_sink(token)

    assert "rejected" in result.lower()
    assert f"not supported on {expected_os}" in result
    assert sink == []


@pytest.mark.asyncio
async def test_propose_device_action_rejects_unrecognised_os() -> None:
    """An explicit unrecognised OS fails closed at proposal time."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details="Plan9 1.0")
    finally:
        db.close()

    sink = []
    token = set_tool_proposal_sink(sink)
    try:
        result = await propose_device_action("health_check", "LIN-001", "check")
    finally:
        reset_tool_proposal_sink(token)

    assert "rejected" in result.lower()
    assert "not recognised" in result
    assert "Plan9 1.0" in result
    assert sink == []


@pytest.mark.asyncio
async def test_propose_device_action_accepts_supported_action_on_os() -> None:
    """A supported action on Linux still records a proposal."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details="Ubuntu 24.04")
    finally:
        db.close()

    sink = []
    token = set_tool_proposal_sink(sink)
    try:
        result = await propose_device_action(
            "run_command_unprivileged",
            "LIN-001",
            "inspect OS",
            params='{"command": "uname -a"}',
        )
    finally:
        reset_tool_proposal_sink(token)

    assert "Recorded proposal" in result
    assert len(sink) == 1
    assert sink[0].action == "run_command_unprivileged"


@pytest.mark.asyncio
async def test_propose_fleet_action_rejects_devices_with_unsupported_os() -> None:
    """Fleet proposals reject devices whose OS cannot run the action."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details="Ubuntu 24.04")
    finally:
        db.close()

    sink = []
    token = set_tool_proposal_sink(sink)
    try:
        result = await propose_fleet_action(
            action="install_program",
            site_id="site-os",
            rationale="install package",
            params='{"package": "Notepad++.Notepad++"}',
        )
    finally:
        reset_tool_proposal_sink(token)

    assert "Recorded 0 fleet proposal" in result
    assert "LIN-001" in result
    assert "not supported on Linux" in result
    assert sink == []


def test_policy_rejects_action_unsupported_on_device_os() -> None:
    """Plan policy rejects Windows-only actions on a Linux target."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details="Ubuntu 24.04")
        plan = _make_plan(
            db,
            "LIN-001",
            action="install_program",
            params={"package": "Notepad++.Notepad++"},
        )
        result = evaluate_plan(db, plan)
    finally:
        db.close()

    assert not result.allowed
    assert any(
        "not supported on Linux" in reason and "install_program" in reason
        for reason in result.reasons
    ), result.reasons


def test_policy_accepts_action_supported_on_device_os() -> None:
    """Plan policy allows a Windows-only action on a Windows target."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details="Windows 11")
        plan = _make_plan(
            db,
            "LIN-001",
            action="install_program",
            params={"package": "Notepad++.Notepad++"},
        )
        result = evaluate_plan(db, plan)
    finally:
        db.close()

    assert result.allowed, result.reasons


def test_policy_rejects_android_unsupported_command_with_os_name() -> None:
    """Android-specific rejection names Android in the policy reason."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details="Android 14")
        plan = _make_plan(
            db,
            "LIN-001",
            action="run_command",
            params={"command": "id"},
        )
        result = evaluate_plan(db, plan)
    finally:
        db.close()

    assert not result.allowed
    assert any(
        "not supported on Android" in reason and "run_command" in reason
        for reason in result.reasons
    ), result.reasons


def test_policy_rejects_explicit_unrecognised_os() -> None:
    """Policy fails closed for an explicit unknown OS and names its value."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details="Plan9 1.0")
        plan = _make_plan(db, "LIN-001", action="health_check")
        result = evaluate_plan(db, plan)
    finally:
        db.close()

    assert not result.allowed
    assert any(
        "Plan9 1.0" in reason and "not recognised" in reason
        for reason in result.reasons
    ), result.reasons


def test_policy_keeps_missing_os_legacy_compatible() -> None:
    """A device with no os_details is not OS-rejected by policy."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details=None)
        plan = _make_plan(
            db,
            "LIN-001",
            action="install_program",
            params={"package": "Notepad++.Notepad++"},
        )
        result = evaluate_plan(db, plan)
    finally:
        db.close()

    assert result.allowed, result.reasons


def test_policy_step_evaluation_rejects_action_unsupported_on_os() -> None:
    """Per-step dispatch policy also enforces the target device OS."""
    db = homepot.database.SessionLocal()
    try:
        _seed_device(db, os_details="Ubuntu 24.04")
        plan = _make_plan(
            db,
            "LIN-001",
            action="install_program",
            params={"package": "Notepad++.Notepad++"},
        )
        result = evaluate_step(db, plan.steps[0], plan=plan)
    finally:
        db.close()

    assert not result.allowed
    assert any("not supported on Linux" in reason for reason in result.reasons)


def test_command_payload_reference_includes_os_support_summaries() -> None:
    """The AI command reference lists each command's supported OS families."""
    knowledge = SystemKnowledge(workspace_root)
    ref = knowledge.get_command_payload_reference()

    assert "[COMMAND PAYLOAD REFERENCE]" in ref
    assert "Supported OS:" in ref
    winget_pos = ref.index("- bootstrap_winget —")
    winget_snippet = ref[winget_pos : winget_pos + 300]
    assert "Supported OS: Windows" in winget_snippet
    run_pos = ref.index("- run_command —")
    run_snippet = ref[run_pos : run_pos + 400]
    assert "Supported OS: Linux, macOS, Windows" in run_snippet


def test_command_payload_reference_filters_by_focus_os() -> None:
    """The AI command reference can be filtered to a focus device OS."""
    knowledge = SystemKnowledge(workspace_root)

    linux_ref = knowledge.get_command_payload_reference(focus_os="linux")
    assert "FOCUS DEVICE OS: Linux" in linux_ref
    assert "- run_command —" in linux_ref
    assert "- install_program —" not in linux_ref
    assert "- bootstrap_winget —" not in linux_ref
    assert "- set_wifi_policy —" not in linux_ref

    android_ref = knowledge.get_command_payload_reference(focus_os="android")
    assert "FOCUS DEVICE OS: Android" in android_ref
    assert "- update_config —" in android_ref
    assert "- collect_support_bundle —" in android_ref
    assert "- run_command —" not in android_ref
    assert "- tail_system_log —" not in android_ref

    ios_ref = knowledge.get_command_payload_reference(focus_os="ios")
    assert "No AI-proposable commands are supported on iOS." in ios_ref


def test_system_prompt_focus_os_appends_after_cached_prefix() -> None:
    """Focus OS guidance is appended without changing the cached prefix."""
    knowledge = SystemKnowledge(workspace_root)
    base = knowledge.get_system_prompt()
    linux_prompt = knowledge.get_system_prompt(focus_device_os="linux")

    assert linux_prompt.startswith(base)
    tail = linux_prompt[len(base) :]
    assert "[FOCUS DEVICE OS COMMAND FILTER]" in tail
    assert "Focus device OS family: Linux (linux)." in tail
    assert "Do not propose these actions on this OS:" in tail
    assert "install_program" in tail

    unknown_prompt = knowledge.get_system_prompt(focus_device_os="Plan9 1.0")
    unknown_tail = unknown_prompt[len(base) :]
    assert "Unrecognised OS family" in unknown_tail


@pytest.mark.asyncio
async def test_run_agent_binds_focus_device_os_for_tools_and_prompt() -> None:
    """run_agent exposes focus OS to tools and resets it afterwards."""
    mock_llm = MagicMock()

    tool_response = MagicMock()
    tool_response.message.content = ""
    tool_call = MagicMock()
    tool_call.function.name = "get_device_status"
    tool_call.function.arguments = {"device_id": "LIN-001"}
    tool_response.message.tool_calls = [tool_call]

    final_response = MagicMock()
    final_response.message.content = "done"
    final_response.message.tool_calls = None
    mock_llm.generate_with_tools.side_effect = [tool_response, final_response]

    seen = {}

    async def fake_exec(name, args, allowed=None):
        seen["os"] = get_tool_focus_device_os()
        return "data"

    with patch("ai.agent._execute_tool", new=AsyncMock(side_effect=fake_exec)):
        result = await run_agent(
            query="Check LIN-001",
            context="[CONTEXT]",
            llm=mock_llm,
            device_id="LIN-001",
            focus_device_os="linux",
        )

    assert result.response == "done"
    assert seen["os"] == "linux"
    assert get_tool_focus_device_os() is None
    first_messages = mock_llm.generate_with_tools.call_args_list[0].kwargs["messages"]
    system_content = first_messages[0]["content"]
    assert "Current device OS family: linux" in system_content
    assert "Only propose actions and Compose templates supported on this OS" in (
        system_content
    )
