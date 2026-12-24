"""Tests for the Phase 3 AI action-delegation executor.

Covers the policy engine, the executor's command queueing + snapshot capture,
the verifier's success/failure/rollback state machine, and the execute
endpoint. Execution is driven with an in-memory fake command service so the
state machine is fully deterministic and needs no live device.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import os
import sys
from types import SimpleNamespace
from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, MagicMock

current_dir = os.path.dirname(os.path.abspath(__file__))
workspace_root = os.path.abspath(os.path.join(current_dir, "../../"))
if workspace_root not in sys.path:
    sys.path.insert(0, workspace_root)

from fastapi.testclient import TestClient  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from ai.actions import ActionProposal  # noqa: E402
from homepot.app.ai_ops.executor import command_payload, start_execution  # noqa: E402
from homepot.app.ai_ops.policy import evaluate_plan  # noqa: E402
from homepot.app.ai_ops.retry import (  # noqa: E402
    BACKOFF_BASE_SECONDS,
    BACKOFF_MAX_SECONDS,
    DEFAULT_MAX_RETRIES,
    backoff_seconds,
)
from homepot.app.ai_ops.rollback import begin_rollback  # noqa: E402
from homepot.app.ai_ops.verifier import reconcile_plan  # noqa: E402
from homepot.app.auth_utils import create_access_token, hash_password  # noqa: E402
from homepot.app.models.AnalyticsModel import AIActionOutcome, utc_now  # noqa: E402
from homepot.app.repositories.ai_action_repository import (  # noqa: E402
    AIActionRepository,
)
from homepot.audit import AuditEventType  # noqa: E402
from homepot.config import reload_settings  # noqa: E402
import homepot.database  # noqa: E402
from homepot.models import (  # noqa: E402
    Base,
    Device,
    LifecycleState,
    Site,
    SiteMembership,
    User,
)


@pytest.fixture(autouse=True)
def mock_db_url(tmp_path, monkeypatch):
    """Use a temporary file database for these tests."""
    db_url = f"sqlite:///{tmp_path / 'exec.db'}"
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
    engine.dispose()


class FakeCommandService:
    """Minimal async command store for deterministic execution tests."""

    def __init__(self) -> None:
        """Initialize an empty command store."""
        self.created = []
        self.commands: Dict[str, SimpleNamespace] = {}

    async def create_device_command(
        self,
        device_id: int,
        command_type: str,
        payload: Optional[Dict[str, Any]] = None,
        issued_by: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> SimpleNamespace:
        """Record and return a fake device command."""
        command = SimpleNamespace(
            command_id=f"cmd-{len(self.created) + 1}",
            device_id=device_id,
            command_type=command_type,
            payload=payload,
            issued_by=issued_by,
            status="pending",
            result=None,
            idempotency_key=idempotency_key,
        )
        self.created.append(command)
        self.commands[command.command_id] = command
        return command

    async def get_command(self, command_id: str) -> Optional[SimpleNamespace]:
        """Return a previously created fake command, if any."""
        return self.commands.get(command_id)


def _make_user(db, email, *, is_admin=False):
    user = User(
        email=email,
        username=email.split("@")[0],
        hashed_password=hash_password("pass"),
        is_admin=is_admin,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _seed(db, *, lifecycle=LifecycleState.ACTIVE.value, config=None):
    """Create a site, one device, an admin, a member tech and a non-member."""
    site = Site(site_id="site-a", name="Site A", location="Lab A")
    db.add(site)
    db.commit()
    db.refresh(site)

    device = Device(
        device_id="POS-A",
        name="POS A",
        device_type="pos_terminal",
        site_id=site.id,
        lifecycle_state=lifecycle,
        device_permissions={"root_access": True},
    )
    if config is not None:
        device.config = config
    db.add(device)

    admin = _make_user(db, "admin@exec.test", is_admin=True)
    tech = _make_user(db, "tech@exec.test")
    nonmember = _make_user(db, "none@exec.test")
    db.add(SiteMembership(user_id=tech.id, site_id=site.id, role="manager"))
    db.commit()
    return {
        "site": site,
        "device": device,
        "admin": admin,
        "tech": tech,
        "nonmember": nonmember,
    }


def _make_plan(db, device_id, *, action="restart", params=None, status="approved"):
    """Create a plan (default: single approved step) via the repository."""
    proposals = [ActionProposal(action, device_id, params or {}, "why", "T2", True)]
    return AIActionRepository(db).create_plan(
        proposals,
        risk_tier="T2",
        reversible=True,
        created_by="ai@exec.test",
        status=status,
    )


def _queue_plan(db, device_id, *, action="restart", params=None):
    """Create an approved plan and execute it into the fake queue."""
    plan = _make_plan(db, device_id, action=action, params=params)
    fake = FakeCommandService()
    plan, _ = asyncio.run(start_execution(db, plan, "t", db_service=fake))
    return plan, fake


def _headers(email):
    """Build an Authorization header for the given user."""
    return {"Authorization": f"Bearer {create_access_token({'sub': email})}"}


# --------------------------------------------------------------------------
# Policy engine
# --------------------------------------------------------------------------


def test_policy_allows_active_device_with_permission():
    """An active device that granted root_access passes policy."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        result = evaluate_plan(db, _make_plan(db, "POS-A"))
        assert result.allowed
        assert result.reasons == []
    finally:
        db.close()


def test_policy_blocks_inactive_device():
    """A non-active device is refused."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, lifecycle=LifecycleState.SUSPENDED.value)
        result = evaluate_plan(db, _make_plan(db, "POS-A"))
        assert not result.allowed
        assert any("not active" in reason for reason in result.reasons)
    finally:
        db.close()


def test_policy_blocks_missing_permission():
    """A device without the action's permission is refused."""
    db = homepot.database.SessionLocal()
    try:
        seed = _seed(db)
        seed["device"].device_permissions = {"root_access": False}
        db.commit()
        result = evaluate_plan(db, _make_plan(db, "POS-A"))
        assert not result.allowed
        assert any("root_access" in reason for reason in result.reasons)
    finally:
        db.close()


def test_policy_accepts_android_manage_access_for_supported_commands():
    """Android Manage-tier actions accept manage_access instead of root_access."""
    db = homepot.database.SessionLocal()
    try:
        seed = _seed(db)
        seed["device"].os_details = "Android 14"
        seed["device"].device_permissions = {
            "root_access": False,
            "manage_access": True,
        }
        db.commit()
        for action in (
            "update_app",
            "rollback_app",
            "restart",
            "restart_agent",
            "update_config",
            "set_screen_lock_policy",
            "set_app_policy",
            "start_program",
            "stop_program",
            "run_command_unprivileged",
        ):
            params = {}
            if action == "update_config":
                params = {"config": {"volume": 40}}
            elif action == "set_app_policy":
                params = {
                    "mode": "blocklist",
                    "apps": [{"package": "com.example.bad"}],
                }
            elif action == "start_program":
                params = {"path": "com.example.app"}
            elif action == "stop_program":
                params = {"name": "com.example.app"}
            elif action == "run_command_unprivileged":
                params = {"command": "id"}
            result = evaluate_plan(
                db, _make_plan(db, "POS-A", action=action, params=params)
            )
            assert result.allowed, (action, result.reasons)

        seed["device"].device_permissions = {
            "root_access": True,
            "manage_access": False,
        }
        db.commit()
        for action, params in (
            ("update_app", {}),
            ("run_command_unprivileged", {"command": "id"}),
        ):
            denied = evaluate_plan(
                db, _make_plan(db, "POS-A", action=action, params=params)
            )
            assert not denied.allowed
            assert any("manage_access" in reason for reason in denied.reasons)

        # Commands Android cannot perform stay root-gated.
        seed["device"].device_permissions = {
            "root_access": False,
            "manage_access": True,
        }
        db.commit()
        for action in ("run_command", "shutdown", "set_wifi_policy"):
            params = {}
            if action == "run_command":
                params = {"command": "id"}
            elif action == "set_wifi_policy":
                params = {"mode": "blocklist", "networks": ["x"]}
            blocked = evaluate_plan(
                db, _make_plan(db, "POS-A", action=action, params=params)
            )
            assert not blocked.allowed
            assert any("root_access" in reason for reason in blocked.reasons)
    finally:
        db.close()


def test_policy_blocks_unknown_action():
    """An action not declared in the registry is refused."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan = _make_plan(db, "POS-A")
        plan.steps[0].action = "rm_rf"
        db.commit()
        result = evaluate_plan(db, plan)
        assert not result.allowed
        assert any("Unknown action" in reason for reason in result.reasons)
    finally:
        db.close()


def test_policy_enforces_blast_radius():
    """A plan exceeding the device limit is refused."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        result = evaluate_plan(db, _make_plan(db, "POS-A"), max_devices=0)
        assert not result.allowed
        assert any("blast-radius" in reason for reason in result.reasons)
    finally:
        db.close()


# --------------------------------------------------------------------------
# Executor
# --------------------------------------------------------------------------


def test_start_execution_queues_commands():
    """Each step becomes one queued device command."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(db, "POS-A")
        assert plan.status == "executing"
        assert plan.steps[0].status == "queued"
        assert plan.steps[0].command_id == "cmd-1"
        assert fake.created[0].command_type == "restart"
        assert fake.created[0].issued_by == "ai:t"
        assert fake.created[0].payload == {"title": "Reboot System", "data": {}}
    finally:
        db.close()


def test_start_execution_logs_command_queued(monkeypatch):
    """AI-dispatched commands emit the same queue audit event as operators."""
    audit_logger = MagicMock()
    audit_logger.log_event = AsyncMock()
    monkeypatch.setattr("homepot.audit.get_audit_logger", lambda: audit_logger)

    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, _ = _queue_plan(db, "POS-A")

        assert audit_logger.log_event.await_count == 1
        call = audit_logger.log_event.await_args
        assert call.kwargs["event_type"] == AuditEventType.COMMAND_QUEUED
        assert "restart" in call.kwargs["description"]
        assert "cmd-1" in call.kwargs["description"]
        assert call.kwargs["new_values"]["command_id"] == "cmd-1"
        assert call.kwargs["event_metadata"]["source"] == "ai"
        assert call.kwargs["event_metadata"]["plan_id"] == plan.plan_id
    finally:
        db.close()


def test_start_execution_snapshots_config_for_rollback():
    """update_config captures the prior value and wraps the payload."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10, "volume": 5})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        assert plan.steps[0].rollback_params == {"previous": {"brightness": 10}}
        assert fake.created[0].payload == {
            "title": "Apply Configuration",
            "data": {"brightness": 80},
        }
    finally:
        db.close()


def test_start_execution_blocked_leaves_nothing_queued():
    """A policy block records status=blocked and queues nothing."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, lifecycle=LifecycleState.SUSPENDED.value)
        plan = _make_plan(db, "POS-A")
        fake = FakeCommandService()
        plan, policy = asyncio.run(start_execution(db, plan, "t", db_service=fake))
        assert not policy.allowed
        assert plan.status == "blocked"
        assert fake.created == []
        assert plan.steps[0].status == "pending"
    finally:
        db.close()


def test_restart_service_payload_passes_service_name():
    """restart_service passes service_name through; the agent picks the OS command."""
    step = type(
        "Step", (), {"action": "restart_service", "params": {"service_name": "spooler"}}
    )()
    payload = command_payload(step)
    assert payload["title"] == "Restart Service"
    assert payload["data"] == {"service_name": "spooler"}


def test_restart_agent_payload_is_empty():
    """restart_agent takes no params and carries the 'Restart Agent' title."""
    step = type("Step", (), {"action": "restart_agent", "params": {}})()
    payload = command_payload(step)
    assert payload["title"] == "Restart Agent"
    assert payload["data"] == {}


def test_update_app_payload_is_empty():
    """update_app takes no params and carries the 'Update User App' title."""
    step = type("Step", (), {"action": "update_app", "params": {}})()
    payload = command_payload(step)
    assert payload["title"] == "Update User App"
    assert payload["data"] == {}


def test_rollback_app_payload_is_empty():
    """rollback_app takes no params and carries the 'Roll Back User App' title."""
    step = type("Step", (), {"action": "rollback_app", "params": {}})()
    payload = command_payload(step)
    assert payload["title"] == "Roll Back User App"
    assert payload["data"] == {}


# --------------------------------------------------------------------------
# Verifier / rollback
# --------------------------------------------------------------------------


def test_reconcile_completes_successfully():
    """All commands completing marks the plan succeeded with an outcome."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        fake.commands[plan.steps[0].command_id].status = "completed"

        status = asyncio.run(reconcile_plan(db, plan, db_service=fake))

        assert status == "succeeded"
        assert plan.steps[0].status == "done"
        assert plan.outcome is not None
        assert plan.outcome.verified is True
        assert plan.outcome.rolled_back is False
    finally:
        db.close()


def test_reconcile_is_idempotent_after_terminal():
    """Reconciling a finished plan leaves it unchanged."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        fake.commands[plan.steps[0].command_id].status = "completed"
        asyncio.run(reconcile_plan(db, plan, db_service=fake))
        assert asyncio.run(reconcile_plan(db, plan, db_service=fake)) == "succeeded"
    finally:
        db.close()


def test_reconcile_per_key_failure_triggers_rollback():
    """A completed command with a failed key rolls the config back."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        command = fake.commands[plan.steps[0].command_id]
        command.status = "completed"
        command.result = {
            "status": "completed",
            "result": {"results": {"brightness": {"status": "failed"}}},
        }

        assert asyncio.run(reconcile_plan(db, plan, db_service=fake)) == "rolling_back"
        rollback = [c for c in fake.created if c.issued_by == "ai:rollback"]
        assert rollback and rollback[0].payload == {"data": {"brightness": 10}}

        rollback[0].status = "completed"
        assert asyncio.run(reconcile_plan(db, plan, db_service=fake)) == "rolled_back"
        assert plan.outcome.rolled_back is True
        assert plan.outcome.rollback_success is True
    finally:
        db.close()


def test_reconcile_hard_failure_without_rollback_fails():
    """A failed unrestartable step with nothing to undo fails the plan."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(db, "POS-A", action="restart")
        plan.steps[0].max_retries = 0
        db.commit()
        fake.commands[plan.steps[0].command_id].status = "failed"

        assert asyncio.run(reconcile_plan(db, plan, db_service=fake)) == "failed"
        assert plan.outcome.verified is False
        assert plan.outcome.rolled_back is False
    finally:
        db.close()


def test_reconcile_failed_command_captures_result_error():
    """A failed command's result error is surfaced on the step for follow-ups."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(db, "POS-A", action="restart")
        plan.steps[0].max_retries = 0
        db.commit()
        cmd = fake.commands[plan.steps[0].command_id]
        cmd.status = "failed"
        cmd.result = {"error": "winget not found; run bootstrap_winget", "exit_code": 1}

        assert asyncio.run(reconcile_plan(db, plan, db_service=fake)) == "failed"
        assert "winget not found" in plan.steps[0].error
    finally:
        db.close()


def test_reconcile_rollback_command_failure_marks_failed():
    """A failed rollback command ends the plan as failed."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        plan.steps[0].max_retries = 0
        db.commit()
        fake.commands[plan.steps[0].command_id].status = "failed"
        asyncio.run(reconcile_plan(db, plan, db_service=fake))

        rollback = [c for c in fake.created if c.issued_by == "ai:rollback"][0]
        rollback.status = "failed"
        assert asyncio.run(reconcile_plan(db, plan, db_service=fake)) == "failed"
        assert plan.outcome.rollback_success is False
    finally:
        db.close()


def test_reconcile_records_single_outcome():
    """A terminal plan carries exactly one outcome row."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        fake.commands[plan.steps[0].command_id].status = "completed"
        asyncio.run(reconcile_plan(db, plan, db_service=fake))
        asyncio.run(reconcile_plan(db, plan, db_service=fake))

        rows = (
            db.query(AIActionOutcome)
            .filter(AIActionOutcome.plan_id == plan.plan_id)
            .all()
        )
        assert len(rows) == 1
    finally:
        db.close()


def test_begin_rollback_is_idempotent():
    """Running rollback twice queues the inverse command only once."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        plan.steps[0].status = "failed"
        db.commit()

        assert asyncio.run(begin_rollback(db, plan, db_service=fake)) is True
        assert asyncio.run(begin_rollback(db, plan, db_service=fake)) is True

        rollback = [c for c in fake.created if c.issued_by == "ai:rollback"]
        assert len(rollback) == 1
        assert plan.steps[0].rollback_params["previous"] == {"brightness": 10}
    finally:
        db.close()


def test_begin_rollback_logs_command_queued(monkeypatch):
    """Rollback commands also get a queue-side audit event."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        plan.steps[0].status = "failed"
        db.commit()

        audit_logger = MagicMock()
        audit_logger.log_event = AsyncMock()
        monkeypatch.setattr("homepot.audit.get_audit_logger", lambda: audit_logger)

        assert asyncio.run(begin_rollback(db, plan, db_service=fake)) is True
        assert audit_logger.log_event.await_count == 1
        call = audit_logger.log_event.await_args
        assert call.kwargs["event_type"] == AuditEventType.COMMAND_QUEUED
        assert "rollback" in call.kwargs["description"].lower()
        assert "update_config" in call.kwargs["description"]
    finally:
        db.close()


def test_begin_rollback_queues_uninstall_for_completed_install():
    """A completed install is undone by queueing uninstall_program."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(
            db,
            "POS-A",
            action="install_program",
            params={"package": "Notepad++.Notepad++"},
        )
        plan.steps[0].status = "done"
        db.commit()

        assert asyncio.run(begin_rollback(db, plan, db_service=fake)) is True

        inverses = [c for c in fake.created if c.issued_by == "ai:rollback"]
        assert len(inverses) == 1
        assert inverses[0].command_type == "uninstall_program"
        assert inverses[0].payload == {"data": {"package": "Notepad++.Notepad++"}}
    finally:
        db.close()


def test_begin_rollback_does_not_fake_rollback_non_invertible_action():
    """A reversible action without an inverse stays 'done', not 'rolled_back'."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(
            db, "POS-A", action="start_program", params={"path": "notepad.exe"}
        )
        plan.steps[0].status = "done"
        db.commit()

        assert asyncio.run(begin_rollback(db, plan, db_service=fake)) is False
        assert plan.steps[0].status == "done"
        assert [c for c in fake.created if c.issued_by == "ai:rollback"] == []
    finally:
        db.close()


def test_begin_rollback_marks_done_restart_self_reverting():
    """A completed restart is self-reverting and marked rolled back."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(db, "POS-A", action="restart")
        plan.steps[0].status = "done"
        db.commit()

        assert asyncio.run(begin_rollback(db, plan, db_service=fake)) is True
        assert plan.steps[0].status == "rolled_back"
    finally:
        db.close()


def test_rolling_back_without_queued_rollback_fails():
    """A rolling-back plan with an unqueued inverse fails, not false success."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        plan.steps[0].status = "failed"
        plan.status = "rolling_back"
        db.commit()

        assert asyncio.run(reconcile_plan(db, plan, db_service=fake)) == "failed"
        assert plan.outcome.rolled_back is False
        assert plan.outcome.rollback_success is False
    finally:
        db.close()


def test_interrupted_rollback_is_retried_not_falsely_succeeded(monkeypatch):
    """If queueing the rollback fails, the plan retries and never claims success."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db, config={"brightness": 10})
        plan, fake = _queue_plan(
            db, "POS-A", action="update_config", params={"config": {"brightness": 80}}
        )
        command = fake.commands[plan.steps[0].command_id]
        command.status = "completed"
        command.result = {
            "status": "completed",
            "result": {"results": {"brightness": {"status": "failed"}}},
        }

        import homepot.app.ai_ops.verifier as verifier

        real_begin_rollback = verifier.begin_rollback
        calls = {"n": 0}

        async def flaky(db_, plan_, db_service=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("rollback queue unavailable")
            return await real_begin_rollback(db_, plan_, db_service)

        monkeypatch.setattr(verifier, "begin_rollback", flaky)

        with pytest.raises(RuntimeError):
            asyncio.run(reconcile_plan(db, plan, db_service=fake))
        db.refresh(plan)
        assert plan.status == "executing"
        assert plan.outcome is None

        assert asyncio.run(reconcile_plan(db, plan, db_service=fake)) == "rolling_back"
        assert plan.outcome is None
    finally:
        db.close()


# --------------------------------------------------------------------------
# Atomic execute claim
# --------------------------------------------------------------------------


def test_claim_for_execution_is_atomic():
    """Only the first claim of an approved plan succeeds."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan = _make_plan(db, "POS-A")
        repo = AIActionRepository(db)
        assert repo.claim_for_execution(plan.plan_id) is True
        assert repo.claim_for_execution(plan.plan_id) is False
        assert repo.get_plan(plan.plan_id).status == "executing"
    finally:
        db.close()


# --------------------------------------------------------------------------
# Execute endpoint
# --------------------------------------------------------------------------


def test_execute_requires_approval(client: TestClient):
    """A plan that is not approved cannot execute."""
    db = homepot.database.SessionLocal()
    try:
        seed = _seed(db)
        plan = _make_plan(db, "POS-A", status="pending_approval")
        plan_id, tech_email = plan.plan_id, seed["tech"].email
    finally:
        db.close()

    resp = client.post(
        f"/api/v1/ai/action-plans/{plan_id}/execute", headers=_headers(tech_email)
    )
    assert resp.status_code == 409


def test_execute_approved_plan_queues_commands(client: TestClient):
    """Executing an approved plan returns executing and queues a command."""
    db = homepot.database.SessionLocal()
    try:
        seed = _seed(db)
        plan = _make_plan(db, "POS-A")
        plan_id, tech_email = plan.plan_id, seed["tech"].email
    finally:
        db.close()

    resp = client.post(
        f"/api/v1/ai/action-plans/{plan_id}/execute", headers=_headers(tech_email)
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "executing"
    assert body["policy"]["allowed"] is True
    assert body["steps"][0]["status"] == "queued"
    assert body["outcome"] is None

    check = homepot.database.SessionLocal()
    try:
        stored = AIActionRepository(check).get_plan(plan_id)
        assert stored is not None
        assert stored.status == "executing"
    finally:
        check.close()


def test_execute_blocked_plan_returns_blocked_status(client: TestClient):
    """An approved plan that fails policy is blocked, not executed."""
    db = homepot.database.SessionLocal()
    try:
        seed = _seed(db, lifecycle=LifecycleState.SUSPENDED.value)
        plan = _make_plan(db, "POS-A")
        plan_id, tech_email = plan.plan_id, seed["tech"].email
    finally:
        db.close()

    resp = client.post(
        f"/api/v1/ai/action-plans/{plan_id}/execute", headers=_headers(tech_email)
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "blocked"
    assert body["policy"]["allowed"] is False


def test_execute_non_member_is_forbidden(client: TestClient):
    """A caller outside the device's site cannot execute the plan."""
    db = homepot.database.SessionLocal()
    try:
        seed = _seed(db)
        plan = _make_plan(db, "POS-A")
        plan_id, outsider_email = plan.plan_id, seed["nonmember"].email
    finally:
        db.close()

    resp = client.post(
        f"/api/v1/ai/action-plans/{plan_id}/execute", headers=_headers(outsider_email)
    )
    assert resp.status_code in (403, 404)


def test_execute_unknown_plan_is_404(client: TestClient):
    """Executing a non-existent plan returns 404."""
    db = homepot.database.SessionLocal()
    try:
        admin_email = _seed(db)["admin"].email
    finally:
        db.close()

    resp = client.post(
        "/api/v1/ai/action-plans/nope/execute", headers=_headers(admin_email)
    )
    assert resp.status_code == 404


def test_execute_twice_conflicts(client: TestClient):
    """A second execute of the same plan is refused (single execution)."""
    db = homepot.database.SessionLocal()
    try:
        seed = _seed(db)
        plan = _make_plan(db, "POS-A")
        plan_id, tech_email = plan.plan_id, seed["tech"].email
    finally:
        db.close()

    url = f"/api/v1/ai/action-plans/{plan_id}/execute"
    assert client.post(url, headers=_headers(tech_email)).status_code == 200
    assert client.post(url, headers=_headers(tech_email)).status_code == 409


def test_served_app_starts_ai_reconcile_loop():
    """The served app (``homepot.app.main``) must start the reconcile loop.

    Regression: the Phase 3 loop was wired into the legacy ``homepot.main``
    module, but the deployed service runs ``homepot.app.main:app``, so the
    verifier never ran and plans stayed stuck in ``executing`` forever.
    """
    from homepot.app.main import app as served_app

    with TestClient(served_app):
        task = getattr(served_app.state, "ai_execution_task", None)
        assert task is not None, "AI reconcile loop task was not started"
        assert not task.done()

    assert getattr(served_app.state, "ai_execution_task", None) is None


# --------------------------------------------------------------------------
# Retry with backoff (Phase C, roadmap item 13)
# --------------------------------------------------------------------------


def test_new_steps_get_the_default_retry_budget():
    """The repository gives every new step a non-zero retry budget."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan = _make_plan(db, "POS-A")

        step = plan.steps[0]
        assert step.max_retries == DEFAULT_MAX_RETRIES
        assert step.retry_count == 0
        assert step.next_retry_at is None
    finally:
        db.close()


def test_backoff_is_exponential_and_capped():
    """Backoff doubles per retry and is capped by the configured maximum."""
    assert backoff_seconds(0) == BACKOFF_BASE_SECONDS
    assert backoff_seconds(1) == min(BACKOFF_BASE_SECONDS * 2, BACKOFF_MAX_SECONDS)
    assert backoff_seconds(2) == min(BACKOFF_BASE_SECONDS * 4, BACKOFF_MAX_SECONDS)
    assert backoff_seconds(99) == BACKOFF_MAX_SECONDS


def test_transport_failure_schedules_a_backoff_retry():
    """A failed command is re-queued after a backoff window, not failed."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(db, "POS-A", action="restart")
        step = plan.steps[0]
        fake.commands[step.command_id].status = "failed"

        status = asyncio.run(reconcile_plan(db, plan, db_service=fake))

        assert status == "executing"
        assert plan.status == "executing"
        assert plan.outcome is None
        assert step.status == "pending"
        assert step.command_id is None
        assert step.retry_count == 1
        assert step.next_retry_at is not None
        assert step.next_retry_at > utc_now()
    finally:
        db.close()


def test_no_redispatch_while_backoff_is_active():
    """The executor honours ``next_retry_at`` instead of hammering the device."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(db, "POS-A", action="restart")
        step = plan.steps[0]
        fake.commands[step.command_id].status = "failed"
        asyncio.run(reconcile_plan(db, plan, db_service=fake))
        queued = len(fake.created)

        asyncio.run(reconcile_plan(db, plan, db_service=fake))

        assert len(fake.created) == queued
        assert step.command_id is None
        assert step.retry_count == 1
        assert step.next_retry_at is not None
    finally:
        db.close()


def test_retry_is_redispatched_once_backoff_elapses():
    """After the backoff window the step is queued again with a new command."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(db, "POS-A", action="restart")
        step = plan.steps[0]
        fake.commands[step.command_id].status = "failed"
        asyncio.run(reconcile_plan(db, plan, db_service=fake))
        queued = len(fake.created)

        step.next_retry_at = utc_now() - timedelta(seconds=1)
        db.commit()

        asyncio.run(reconcile_plan(db, plan, db_service=fake))

        assert len(fake.created) == queued + 1
        assert step.status == "queued"
        assert step.command_id is not None
        assert step.next_retry_at is None
    finally:
        db.close()


def test_retries_exhausted_then_plan_fails():
    """Once the retry budget is spent a transport failure is terminal."""
    db = homepot.database.SessionLocal()
    try:
        _seed(db)
        plan, fake = _queue_plan(db, "POS-A", action="restart")
        step = plan.steps[0]
        step.max_retries = 1
        db.commit()

        # Attempt 1 fails -> retry 1 is scheduled.
        fake.commands[step.command_id].status = "failed"
        asyncio.run(reconcile_plan(db, plan, db_service=fake))
        assert step.retry_count == 1
        assert step.next_retry_at is not None

        # Let the window elapse, then re-dispatch.
        step.next_retry_at = utc_now() - timedelta(seconds=1)
        db.commit()
        asyncio.run(reconcile_plan(db, plan, db_service=fake))
        assert step.command_id is not None

        # Attempt 2 fails -> retries are exhausted -> plan failed.
        fake.commands[step.command_id].status = "failed"
        status = asyncio.run(reconcile_plan(db, plan, db_service=fake))

        assert status == "failed"
        assert plan.outcome is not None
        assert plan.outcome.verified is False
    finally:
        db.close()
