"""AI action-delegation approval endpoints (Phase 2).

Technicians review AI-proposed action plans and approve or reject them. This is
the human-in-the-loop gate: **no action is executed here** (execution is
Phase 3). Every decision is audited with its actor and device scope.

Scoping: an approval is a privileged action, so it is role- and scope-checked
with ``verify_device_belongs_to_user(..., minimum_role="manager")`` (admins
bypass), not a bare admin check. Lists are filtered to the caller's accessible
devices.

See docs/ai-delegation-plan.md sections 6 (state machine), 10 (approval & RBAC)
and 11 (explainability).
"""

import asyncio
import json
import logging
from typing import Any, AsyncGenerator, Dict, List, Optional, Set, cast

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session as SASession

from homepot.app.ai_ops.executor import dispatch_ready_steps, start_execution
from homepot.app.auth_utils import (
    get_accessible_site_ids,
    require_user,
    verify_device_belongs_to_user,
)
from homepot.app.models.AnalyticsModel import AIActionPlan
from homepot.app.repositories.ai_action_repository import AIActionRepository
from homepot.app.schemas.schemas import UserDict
from homepot.app.utils.sse_limits import guarded_sse_stream, try_acquire_sse_slot
from homepot.audit import AuditEventType, get_audit_logger
from homepot.config import get_settings, resolve_page_limit
from homepot.database import get_db
from homepot.models import Device, User

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_user())])

# Statuses a technician may still act on. Everything else is terminal.
REVIEWABLE_STATUSES: Set[str] = {"pending_approval"}


class DecisionRequest(BaseModel):
    """Body for an approve/reject decision."""

    reason: Optional[str] = None


def _serialize_plan(plan: AIActionPlan) -> Dict[str, Any]:
    """Serialize a plan (with steps, approvals and trust) for the API."""
    return {
        "plan_id": plan.plan_id,
        "status": plan.status,
        "risk_tier": plan.risk_tier,
        "reversible": plan.reversible,
        "rationale": plan.rationale,
        "created_at": plan.created_at.isoformat() if plan.created_at else None,
        "created_by": plan.created_by,
        "provenance": plan.provenance,
        "trust": {
            "mode": plan.trust_mode,
            "score": plan.trust_score,
            "passed_gates": plan.passed_gates,
            "failed_gate": plan.failed_gate,
        },
        "evidence": plan.evidence,
        "steps": [
            {
                "step_id": step.step_id,
                "seq": step.seq,
                "action": step.action,
                "target_device_id": step.target_device_id,
                "params": step.params,
                "status": step.status,
                "depends_on_step_id": getattr(step, "depends_on_step_id", None),
                "result": getattr(step, "result", None),
                "error": getattr(step, "error", None),
                "started_at": (
                    step.started_at.isoformat()
                    if getattr(step, "started_at", None)
                    else None
                ),
                "completed_at": (
                    step.completed_at.isoformat()
                    if getattr(step, "completed_at", None)
                    else None
                ),
                "approval_required": getattr(step, "approval_required", False),
                "command_id": getattr(step, "command_id", None),
                "retry_count": getattr(step, "retry_count", 0),
                "max_retries": getattr(step, "max_retries", 3),
                "next_retry_at": (
                    step.next_retry_at.isoformat()
                    if getattr(step, "next_retry_at", None)
                    else None
                ),
                "last_error": getattr(step, "last_error", None),
                "idempotency_key": getattr(step, "idempotency_key", None),
            }
            for step in plan.steps
        ],
        "approvals": [
            {
                "actor": approval.actor,
                "decision": approval.decision,
                "reason": approval.reason,
                "decided_at": (
                    approval.decided_at.isoformat() if approval.decided_at else None
                ),
            }
            for approval in plan.approvals
        ],
        "outcome": (
            {
                "verified": plan.outcome.verified,
                "rolled_back": plan.outcome.rolled_back,
                "rollback_success": plan.outcome.rollback_success,
                "error": plan.outcome.error,
                "recorded_at": (
                    plan.outcome.recorded_at.isoformat()
                    if plan.outcome.recorded_at
                    else None
                ),
                "provenance": plan.outcome.provenance,
            }
            if plan.outcome is not None
            else None
        ),
    }


@router.get("/action-plans/summary", tags=["AI Action Delegation"])
async def get_action_plan_summary(
    days: int = 30,
    created_by: Optional[str] = None,
    os_family: Optional[str] = None,
    recent_status: Optional[str] = Query(
        None, description="Limit the recent list to plans in this status"
    ),
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """Return cross-session task aggregation (counts by status + recent plans).

    Aggregates only plans targeting paired devices (pending/active/suspended)
    so the overview reflects the live fleet; the approval badge is still
    calculated across unpaired targets.
    """
    db_user = _get_db_user(db, current_user)
    repo = AIActionRepository(db)

    accessible = None
    if not db_user.is_admin:
        accessible = _accessible_device_ids(db, db_user)

    return repo.plan_summary(
        accessible_device_ids=accessible,
        created_by=created_by,
        days=days,
        os_family=os_family,
        paired_only=True,
        recent_status=recent_status,
    )


@router.get("/reliability", tags=["AI Action Delegation"])
async def get_ai_reliability(
    days: int = 30,
    action_type: Optional[str] = None,
    os_family: Optional[str] = None,
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Return per-action-type reliability metrics for AI delegation."""
    from ai.analytics_service import AIAnalyticsService

    return await AIAnalyticsService.get_ai_action_reliability(
        action_type=action_type, days=days, os_family=os_family
    )


@router.get("/autonomy", tags=["AI Action Delegation"])
async def get_autonomy_levels(
    os_family: Optional[str] = None,
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Return current autonomy levels for all action types.

    When ``os_family`` is specified, returns levels for that OS family only.
    Otherwise returns fleet-wide aggregates.
    """
    from homepot.app.ai_ops.autonomy import (
        hydrate_autonomy_from_reliability,
    )

    controller = await hydrate_autonomy_from_reliability(days=30, os_family=os_family)

    if os_family is not None:
        levels = {
            at: lvl for (at, osf), lvl in controller._levels.items() if osf == os_family
        }
        return {
            action_type: {
                "level": level.level,
                "sample_count": level.sample_count,
                "success_rate": level.success_rate,
                "rollback_proven": level.rollback_proven,
                "last_updated": level.last_updated,
                "os_family": level.os_family,
            }
            for action_type, level in levels.items()
        }

    # Fleet-wide: include per-OS breakdown
    fleet_levels = controller.all_levels()
    by_os_all = controller.all_levels_by_os()
    result = {}
    for action_type, level in fleet_levels.items():
        os_breakdown = {}
        for osf, os_level in by_os_all.get(action_type, {}).items():
            if osf is None:
                continue
            os_breakdown[osf] = {
                "level": os_level.level,
                "sample_count": os_level.sample_count,
                "success_rate": os_level.success_rate,
                "rollback_proven": os_level.rollback_proven,
            }
        result[action_type] = {
            "level": level.level,
            "sample_count": level.sample_count,
            "success_rate": level.success_rate,
            "rollback_proven": level.rollback_proven,
            "last_updated": level.last_updated,
            "os_family": level.os_family,
            "by_os": os_breakdown,
        }
    return result


@router.get("/calibration", tags=["AI Action Delegation"])
async def get_confidence_calibration(
    days: int = 30,
    os_family: Optional[str] = None,
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Return trust-score vs. observed-success calibration (Phase D, item 15)."""
    from ai.analytics_service import AIAnalyticsService

    return await AIAnalyticsService.get_confidence_calibration(
        days=days, os_family=os_family
    )


def _get_db_user(db: SASession, current_user: UserDict) -> User:
    """Load the ORM user for the authenticated caller."""
    db_user = cast(
        User, db.query(User).filter(User.email == current_user["email"]).first()
    )
    if db_user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="User not found"
        )
    return db_user


def _accessible_device_ids(db: SASession, db_user: User) -> Optional[List[str]]:
    """Return business device_ids the user can access, or ``None`` for admins."""
    site_pks = get_accessible_site_ids(db_user, db)
    return AIActionRepository(db).accessible_device_ids(site_pks)


def _plan_targets(plan: AIActionPlan) -> List[str]:
    """Return distinct device_ids targeted by a plan's steps (order preserved)."""
    targets: List[str] = []
    seen: Set[str] = set()
    for step in plan.steps:
        device_id = step.target_device_id
        if not device_id or device_id in seen:
            continue
        seen.add(device_id)
        targets.append(device_id)
    return targets


def _authorize_plan(
    db: SASession, db_user: User, plan: AIActionPlan, require_devices: bool = True
) -> List[str]:
    """Verify operator access to every targeted device; return the targets.

    ``require_devices`` controls whether a target device that no longer exists
    is an error. Reject/cancel pass ``False`` so a stale proposal (e.g. one
    targeting a device that has since been removed) can still be dismissed;
    approve/execute keep ``True`` because acting on a missing device is
    meaningless.
    """
    targets = _plan_targets(plan)
    for device_id in targets:
        device = db.query(Device).filter(Device.device_id == device_id).first()
        if device is None:
            if require_devices:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Target device not found: {device_id}",
                )
            continue
        verify_device_belongs_to_user(db_user, device, db, minimum_role="manager")
    return targets


@router.get("/action-plans", tags=["AI Action Delegation"])
async def list_action_plans(
    plan_status: Optional[str] = Query(
        None, alias="status", description="Filter by plan status"
    ),
    session_id: Optional[str] = Query(
        None, description="Filter by investigation session id"
    ),
    run_id: Optional[str] = Query(None, description="Filter by investigation run id"),
    limit: Optional[int] = Query(
        None, ge=1, description="Rows to return (default and cap: API paging settings)"
    ),
    offset: int = Query(0, ge=0),
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """List AI action plans, newest first, scoped to the caller's devices."""
    db_user = _get_db_user(db, current_user)
    repo = AIActionRepository(db)
    plans = repo.list_plans(
        statuses={plan_status} if plan_status else None,
        accessible_device_ids=_accessible_device_ids(db, db_user),
        session_id=session_id,
        run_id=run_id,
        limit=resolve_page_limit(limit),
        offset=offset,
    )
    return {
        "plans": [_serialize_plan(plan) for plan in plans],
        "count": len(plans),
    }


@router.get("/action-plans/stream", tags=["AI Action Delegation"])
async def stream_action_plans(
    plan_status: Optional[str] = Query(
        None, alias="status", description="Filter by plan status"
    ),
    days: int = Query(30, ge=1, le=365),
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> StreamingResponse:
    """Stream AI action plan status changes over SSE.

    Emits a ``plan`` event whenever a plan's status (or any step's status)
    changes, and a ``heartbeat`` event every 15 seconds to keep the
    connection alive. The client (EventSource) auto-reconnects on drop.

    This replaces the frontend's polling loops for instant updates.
    """
    db_user = _get_db_user(db, current_user)
    accessible = _accessible_device_ids(db, db_user)
    if not try_acquire_sse_slot():
        raise HTTPException(
            status_code=503,
            detail="Too many active event streams; try again shortly.",
            headers={"Retry-After": "5"},
        )

    async def event_stream() -> AsyncGenerator[str, None]:
        known: dict = {}  # plan_id -> (status, step_statuses_tuple)
        last_heartbeat = asyncio.get_event_loop().time()
        deadline = asyncio.get_event_loop().time() + 300  # 5 min max, then reconnect

        while asyncio.get_event_loop().time() < deadline:
            try:
                # This stream keeps one session for its whole lifetime. Expire
                # identity-mapped instances before each poll so status changes
                # committed by the reconcile loop in other sessions are seen
                # without waiting for the client to reconnect.
                db.expire_all()

                # Fetch plans scoped to accessible devices
                plans = []
                try:
                    from homepot.app.repositories.ai_action_repository import (
                        AIActionRepository as _Repo,
                    )

                    _repo = _Repo(db)
                    plans = _repo.list_plans(
                        statuses={plan_status} if plan_status else None,
                        accessible_device_ids=accessible,
                        limit=get_settings().api.max_page_size,
                        offset=0,
                    )
                except Exception:
                    plans = []

                for plan in plans:
                    plan_id = plan.plan_id
                    step_statuses = tuple(
                        (s.step_id, s.status) for s in (plan.steps or [])
                    )
                    signature = (plan.status, step_statuses)
                    if known.get(plan_id) != signature:
                        known[plan_id] = signature
                        yield (
                            "event: plan\n"
                            f"data: {json.dumps(_serialize_plan(plan), default=str)}\n\n"
                        )

                now = asyncio.get_event_loop().time()
                if now - last_heartbeat >= 15:
                    yield "event: heartbeat\ndata: {}\n\n"
                    last_heartbeat = now
            except Exception:
                logger.exception("Error while streaming AI action plan updates")
                yield (
                    "event: error\n"
                    f"data: {json.dumps({'error': 'An internal error has occurred.'})}\n\n"
                )

            await asyncio.sleep(0.5)

        yield "event: close\ndata: {}\n\n"

    return StreamingResponse(
        guarded_sse_stream(event_stream()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/action-plans/{plan_id}", tags=["AI Action Delegation"])
async def get_action_plan(
    plan_id: str,
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """Return a single plan if it is within the caller's device scope."""
    db_user = _get_db_user(db, current_user)
    plan = AIActionRepository(db).get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found"
        )

    accessible = _accessible_device_ids(db, db_user)
    if accessible is not None:
        targets = set(_plan_targets(plan))
        if not targets or not targets.issubset(set(accessible)):
            # Do not reveal plans for devices outside the caller's scope.
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found"
            )

    return _serialize_plan(plan)


async def _log_decision(
    current_user: UserDict,
    plan: AIActionPlan,
    event_type: AuditEventType,
    targets: List[str],
) -> None:
    """Best-effort audit of an approval decision; never breaks the request."""
    try:
        audit = get_audit_logger()
        await audit.log_event(
            event_type=event_type,
            description=(
                f"AI proposal {plan.status} | plan={plan.plan_id} | "
                f"risk={plan.risk_tier} | devices={','.join(targets) or 'N/A'}"
            ),
            user_id=current_user.get("user_id"),
            event_metadata={
                "plan_id": plan.plan_id,
                "decision": plan.status,
                "risk_tier": plan.risk_tier,
                "reversible": plan.reversible,
                "target_devices": targets,
                "actor": current_user.get("email"),
            },
        )
    except Exception:
        logger.warning("Failed to audit AI proposal decision", exc_info=True)


async def _decide(
    plan_id: str,
    decision: str,
    payload: DecisionRequest,
    current_user: UserDict,
    db: SASession,
) -> Dict[str, Any]:
    """Shared approve/reject path: scope-check, transition, audit."""
    db_user = _get_db_user(db, current_user)
    repo = AIActionRepository(db)
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found"
        )

    # Scope first, so a caller outside the device's site cannot even learn the
    # plan state (and cannot act on it). Rejecting a stale proposal (whose
    # target device has since been removed) is still allowed; approving one is
    # not.
    targets = _authorize_plan(
        db, db_user, plan, require_devices=(decision == "approved")
    )

    if plan.status not in REVIEWABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Plan is '{plan.status}' and can no longer be "
                f"{decision[:6]}d (only {sorted(REVIEWABLE_STATUSES)} are reviewable)"
            ),
        )

    repo.record_decision(
        plan,
        actor=str(current_user.get("email")),
        decision=decision,
        reason=payload.reason,
        device_scope=targets,
    )

    event = (
        AuditEventType.AI_PROPOSAL_APPROVED
        if decision == "approved"
        else AuditEventType.AI_PROPOSAL_REJECTED
    )
    await _log_decision(current_user, plan, event, targets)

    logger.info(
        "AI proposal %s | plan=%s | actor=%s | devices=%s",
        decision,
        plan.plan_id,
        current_user.get("email"),
        targets,
    )
    return _serialize_plan(plan)


@router.post("/action-plans/{plan_id}/approve", tags=["AI Action Delegation"])
async def approve_action_plan(
    plan_id: str,
    payload: DecisionRequest,
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """Approve an AI action plan. Records the actor; does not execute."""
    return await _decide(plan_id, "approved", payload, current_user, db)


@router.post("/action-plans/{plan_id}/reject", tags=["AI Action Delegation"])
async def reject_action_plan(
    plan_id: str,
    payload: DecisionRequest,
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """Reject an AI action plan, recording the actor and reason."""
    return await _decide(plan_id, "rejected", payload, current_user, db)


async def _log_step_approval(
    current_user: UserDict,
    plan: AIActionPlan,
    step: Any,
    targets: List[str],
    reason: Optional[str],
) -> None:
    """Best-effort audit of a per-step approval; never breaks the request."""
    try:
        audit = get_audit_logger()
        await audit.log_event(
            event_type=AuditEventType.AI_STEP_APPROVED,
            description=(
                f"AI step approved | plan={plan.plan_id} | step={step.step_id} | "
                f"action={step.action} | device={step.target_device_id}"
            ),
            user_id=current_user.get("user_id"),
            event_metadata={
                "plan_id": plan.plan_id,
                "step_id": step.step_id,
                "action": step.action,
                "target_device_id": step.target_device_id,
                "risk_tier": plan.risk_tier,
                "target_devices": targets,
                "actor": current_user.get("email"),
                "reason": reason,
            },
        )
    except Exception:
        logger.warning("Failed to audit AI step approval", exc_info=True)


@router.post(
    "/action-plans/{plan_id}/steps/{step_id}/approve",
    tags=["AI Action Delegation"],
)
async def approve_action_step(
    plan_id: str,
    step_id: str,
    payload: DecisionRequest,
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """Approve one step that carries its own human gate (Phase A item 4).

    Steps the plan marked ``approval_required`` (disruptive actions by default)
    pause after plan approval until an operator releases them individually.
    Approving while the plan is executing re-dispatches the step immediately
    when its dependencies are complete; approving before execution simply
    pre-clears the gate.
    """
    db_user = _get_db_user(db, current_user)
    repo = AIActionRepository(db)
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found"
        )

    # Scope first, so a caller outside the step's site cannot act on it.
    targets = _authorize_plan(db, db_user, plan)

    step = next((s for s in plan.steps if s.step_id == step_id), None)
    if step is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Step not found"
        )

    if not getattr(step, "approval_required", False):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Step does not require per-step approval",
        )
    if plan.status not in ("approved", "executing"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Plan is '{plan.status}' and its steps can no longer be "
                "approved (only 'approved' or 'executing' plans)"
            ),
        )
    if step.status in ("done", "queued", "running", "failed", "skipped"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Step is '{step.status}' and can no longer be approved",
        )

    if step.status != "approved":
        step.status = "approved"
        step.error = None
        db.commit()

    await _log_step_approval(current_user, plan, step, targets, payload.reason)

    if plan.status == "executing":
        # Release the step now rather than waiting for the next reconcile tick.
        try:
            await dispatch_ready_steps(db, plan, str(current_user.get("email")))
        except Exception:
            logger.warning(
                "Step approved but immediate dispatch failed; reconcile will retry",
                exc_info=True,
            )

    db.refresh(plan)
    logger.info(
        "AI step approved | plan=%s | step=%s | actor=%s",
        plan.plan_id,
        step.step_id,
        current_user.get("email"),
    )
    return _serialize_plan(plan)


@router.post("/action-plans/{plan_id}/cancel", tags=["AI Action Delegation"])
async def cancel_action_plan(
    plan_id: str,
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """Cancel an executing AI action plan.

    Moves an ``executing`` plan to ``cancelled`` and prevents further step
    dispatch. Already-queued commands are not recalled, but their results will
    be ignored by the reconcile loop.
    """
    db_user = _get_db_user(db, current_user)
    repo = AIActionRepository(db)
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found"
        )

    targets = _authorize_plan(db, db_user, plan, require_devices=False)

    if plan.status not in ("executing", "approved", "pending_approval"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Plan is '{plan.status}' and cannot be cancelled "
                "(only executing/approved/pending plans cancel)"
            ),
        )

    plan.status = "cancelled"  # type: ignore[assignment]
    db.commit()

    logger.info(
        "AI plan cancelled | plan=%s | actor=%s | devices=%s",
        plan.plan_id,
        current_user.get("email"),
        targets,
    )
    return _serialize_plan(plan)


@router.post("/action-plans/{plan_id}/dry-run", tags=["AI Action Delegation"])
async def dry_run_action_plan(
    plan_id: str,
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """Dry-run an AI action plan (non-destructive preview).

    Re-runs policy checks and computes predicted outcomes for each step
    without queueing any commands. Returns policy reasons and per-step
    predicted changes.
    """
    db_user = _get_db_user(db, current_user)
    repo = AIActionRepository(db)
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found"
        )

    _authorize_plan(db, db_user, plan)

    from homepot.agent.utils.command_poller import preview_command
    from homepot.agent.utils.command_support import command_supported_on_os
    from homepot.app.ai_ops.executor import applied_config, command_payload
    from homepot.app.ai_ops.policy import evaluate_plan, evaluate_step
    from homepot.app.ai_ops.registry import get_action_spec
    from homepot.app.schemas.os_capabilities import os_family as resolve_os_family

    policy = evaluate_plan(db, plan)

    devices_by_id: Dict[str, Optional[Device]] = {}
    step_previews = []
    for step in plan.steps:
        step_policy = evaluate_step(db, step, plan=plan)
        spec = get_action_spec(step.action)
        command_type = spec.command_type if spec is not None else None

        step_device: Optional[Device] = None
        if step.target_device_id:
            if step.target_device_id not in devices_by_id:
                devices_by_id[step.target_device_id] = (
                    db.query(Device)
                    .filter(Device.device_id == step.target_device_id)
                    .first()
                )
            step_device = devices_by_id[step.target_device_id]
        device_family = (
            resolve_os_family(cast(Optional[str], step_device.os_details))
            if step_device is not None
            else None
        )

        generated_command: Optional[str] = None
        if (
            spec is not None
            and device_family
            and command_supported_on_os(spec.command_type, device_family)
        ):
            generated_command = preview_command(
                spec.command_type,
                command_payload(step),
                os_family=device_family,
            )

        preview: Dict[str, Any] = {
            "seq": step.seq,
            "action": step.action,
            "target_device_id": step.target_device_id,
            "command_type": command_type,
            "command_preview": generated_command,
            "policy_allowed": step_policy.allowed,
            "policy_reasons": step_policy.reasons,
        }
        # Compute predicted change
        if step.action in ("update_config", "rollback_config"):
            config = applied_config(step)
            preview["predicted_change"] = {
                "config_keys": list(config.keys()),
                "values": config,
            }
        elif step.action == "restart":
            preview["predicted_change"] = {"action": "device restart"}
        elif step.action == "restart_service":
            params = step.params or {}
            preview["predicted_change"] = {
                "action": f"restart service: {params.get('service_name', 'unknown')}"
            }
        elif step.action in (
            "health_check",
            "list_processes",
            "scan_filesystem",
            "list_installed_programs",
            "list_connections",
        ):
            preview["predicted_change"] = {"action": f"read-only: {step.action}"}
        elif step.action in (
            "start_program",
            "stop_program",
            "install_program",
            "uninstall_program",
            "update_program",
        ):
            params = step.params or {}
            preview["predicted_change"] = {
                "action": (
                    f"{step.action}: "
                    f"{params.get('path') or params.get('name') or params.get('package', 'unknown')}"
                )
            }
        elif step.action in ("run_command", "run_command_unprivileged", "run_script"):
            params = step.params or {}
            preview["predicted_change"] = {
                "action": f"run: {params.get('command', '')[:80]}"
            }
        elif step.action in ("shutdown", "upgrade_all_programs"):
            preview["predicted_change"] = {"action": step.action}
        else:
            preview["predicted_change"] = {"action": step.action}

        step_previews.append(preview)

    return {
        "plan_id": plan.plan_id,
        "policy": {"allowed": policy.allowed, "reasons": policy.reasons},
        "steps": step_previews,
        "dry_run": True,
    }


async def _log_execution(
    current_user: UserDict,
    plan: AIActionPlan,
    event_type: AuditEventType,
    targets: List[str],
) -> None:
    """Best-effort audit of an execution transition; never breaks the request."""
    try:
        await get_audit_logger().log_event(
            event_type=event_type,
            description=(
                f"AI plan {plan.status} | plan={plan.plan_id} | "
                f"risk={plan.risk_tier} | devices={','.join(targets) or 'N/A'}"
            ),
            user_id=current_user.get("user_id"),
            event_metadata={
                "plan_id": plan.plan_id,
                "status": plan.status,
                "risk_tier": plan.risk_tier,
                "reversible": plan.reversible,
                "target_devices": targets,
                "actor": current_user.get("email"),
            },
        )
    except Exception:
        logger.warning("Failed to audit AI plan execution", exc_info=True)


@router.post("/action-plans/{plan_id}/execute", tags=["AI Action Delegation"])
async def execute_action_plan(
    plan_id: str,
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """Execute an *approved* AI action plan (Phase 3).

    Policy is re-checked against live data, then one device command is queued
    per step through the same command path the operator UI uses. Completion is
    asynchronous: the plan moves to ``executing`` and the verifier finalises it
    once the device reports back. Nothing executes without a prior approval.
    """
    db_user = _get_db_user(db, current_user)
    repo = AIActionRepository(db)
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found"
        )

    # Scope first, so a caller outside the device's site cannot trigger it.
    targets = _authorize_plan(db, db_user, plan)

    # Atomically claim the plan so two concurrent requests cannot both execute.
    # Run off the event loop: a blocking write here can wait on a SQLite lock
    # held by a detached async writer (e.g. analytics) that needs this loop to
    # commit, which would otherwise deadlock until the busy timeout.
    if not await run_in_threadpool(repo.claim_for_execution, str(plan.plan_id)):
        db.refresh(plan)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Plan is '{plan.status}' and cannot be executed "
                "(only 'approved' plans execute)"
            ),
        )
    db.refresh(plan)

    plan, policy = await start_execution(db, plan, actor=str(current_user.get("email")))

    if not policy.allowed:
        await _log_execution(
            current_user, plan, AuditEventType.AI_EXECUTION_BLOCKED, targets
        )
    else:
        await _log_execution(
            current_user, plan, AuditEventType.AI_EXECUTION_STARTED, targets
        )

    logger.info(
        "AI plan execute | plan=%s | status=%s | actor=%s | devices=%s",
        plan.plan_id,
        plan.status,
        current_user.get("email"),
        targets,
    )
    result = _serialize_plan(plan)
    result["policy"] = {"allowed": policy.allowed, "reasons": policy.reasons}
    return result


@router.post(
    "/action-plans/{plan_id}/execute-and-wait",
    tags=["AI Action Delegation"],
)
async def execute_and_wait_action_plan(
    plan_id: str,
    timeout_seconds: int = 60,
    current_user: UserDict = Depends(require_user()),
    db: SASession = Depends(get_db),
) -> Dict[str, Any]:
    """Execute an approved plan and wait for a terminal outcome.

    Claims and dispatches the plan like ``execute``, then polls until the
    verifier reports a terminal status (succeeded/failed/rolled_back/blocked/
    rejected/cancelled) or ``timeout_seconds`` elapses. Returns the final
    serialized plan (including its outcome) so a caller can tell whether the
    delegated task succeeded.
    """
    if timeout_seconds < 1:
        timeout_seconds = 1
    if timeout_seconds > 300:
        timeout_seconds = 300

    db_user = _get_db_user(db, current_user)
    repo = AIActionRepository(db)
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found"
        )
    _authorize_plan(db, db_user, plan)

    if not await run_in_threadpool(repo.claim_for_execution, str(plan.plan_id)):
        db.refresh(plan)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Plan is '{plan.status}' and cannot be executed "
                "(only 'approved' plans execute)"
            ),
        )
    db.refresh(plan)

    plan, policy = await start_execution(db, plan, actor=str(current_user.get("email")))
    if not policy.allowed:
        await _log_execution(
            current_user,
            plan,
            AuditEventType.AI_EXECUTION_BLOCKED,
            _authorize_plan(db, db_user, plan),
        )
        return {
            "completed": True,
            "elapsed_seconds": 0,
            "plan": _serialize_plan(plan),
            "policy": {"allowed": policy.allowed, "reasons": policy.reasons},
        }

    await _log_execution(
        current_user,
        plan,
        AuditEventType.AI_EXECUTION_STARTED,
        _authorize_plan(db, db_user, plan),
    )

    import asyncio as _asyncio

    from homepot.app.ai_ops.verifier import reconcile_plan

    start = _asyncio.get_event_loop().time()
    terminal = {
        "succeeded",
        "failed",
        "rolled_back",
        "blocked",
        "rejected",
        "cancelled",
    }
    while True:
        db.refresh(plan)
        if plan.status in terminal:
            break
        elapsed = _asyncio.get_event_loop().time() - start
        if elapsed >= timeout_seconds:
            break
        try:
            await reconcile_plan(db, plan)
        except Exception:
            logger.warning("reconcile failed during wait", exc_info=True)
        await _asyncio.sleep(2)

    elapsed = _asyncio.get_event_loop().time() - start
    db.refresh(plan)
    return {
        "completed": plan.status in terminal,
        "elapsed_seconds": round(elapsed, 1),
        "plan": _serialize_plan(plan),
    }
