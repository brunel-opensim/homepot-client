"""Repository for AI action-delegation plans (proposal store + review).

This is the write/read path for ``ai_action_plan`` / ``ai_action_step`` /
``ai_approval``. It deliberately contains **no execution logic**: a plan is
recorded with status ``pending_approval`` and a technician either approves or
rejects it (Phase 2). The executor (Phase 3) is a separate, later component.

The repository is backend-only and takes plain proposal-like objects (anything
with ``action``/``target_device_id``/``params``/``rationale``/``risk_tier``/
``reversible``), so it does not import the ``ai`` package and can be used from
any backend context.
"""

from typing import Any, Dict, Iterable, List, Optional, cast
import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from homepot.app.ai_ops.approval import requires_step_approval
from homepot.app.ai_ops.retry import DEFAULT_MAX_RETRIES
from homepot.app.models.AnalyticsModel import (
    AIActionApproval,
    AIActionPlan,
    AIActionStep,
)
from homepot.models import PAIRED_LIFECYCLE_STATES, Device


def _plan_activity_time(plan: Any) -> Any:
    """Return the best timestamp for when a plan last meaningfully changed.

    Terminal plans are ordered by when they settled (outcome recorded or
    last step completed) so a just-succeeded plan surfaces immediately,
    rather than by when it was originally proposed.
    """
    from datetime import datetime as _dt

    outcome = getattr(plan, "outcome", None)
    recorded_at = getattr(outcome, "recorded_at", None) if outcome else None
    if isinstance(recorded_at, _dt):
        return recorded_at
    step_times = [
        completed_at
        for completed_at in (
            getattr(step, "completed_at", None)
            for step in (getattr(plan, "steps", None) or [])
        )
        if isinstance(completed_at, _dt)
    ]
    if step_times:
        return max(step_times)
    updated_at = getattr(plan, "updated_at", None)
    if isinstance(updated_at, _dt):
        return updated_at
    created_at = getattr(plan, "created_at", None)
    if isinstance(created_at, _dt):
        return created_at
    return _dt.min


class AIActionRepository:
    """Persist AI-proposed action plans and their ordered steps."""

    def __init__(self, db: Session) -> None:
        """Initialize the repository with an active SQLAlchemy session."""
        self.db = db

    def create_plan(
        self,
        proposals: List[Any],
        *,
        risk_tier: Optional[str] = None,
        reversible: bool = False,
        source_query_id: Optional[str] = None,
        investigation_session_id: Optional[str] = None,
        investigation_run_id: Optional[str] = None,
        investigation_message_id: Optional[str] = None,
        trust: Optional[Any] = None,
        created_by: Optional[str] = None,
        provenance: str = "ai_proposed",
        status: str = "proposed",
    ) -> AIActionPlan:
        """Create and persist one plan from an ordered list of proposals.

        A single AI turn yields one plan; each proposal becomes a step, in
        order. The trust-envelope snapshot is recorded inline so the durable row
        carries the exact grounding the proposal was based on.
        """
        plan = AIActionPlan(
            source_query_id=source_query_id,
            investigation_session_id=investigation_session_id,
            investigation_run_id=investigation_run_id,
            investigation_message_id=investigation_message_id,
            trust_mode=getattr(getattr(trust, "trust_mode", None), "label", None),
            trust_score=(float(trust.trust_score) if trust is not None else None),
            passed_gates=(list(trust.passed_gate_ids) if trust is not None else None),
            failed_gate=(trust.failed_gate_id if trust is not None else None),
            risk_tier=risk_tier,
            status=status,
            reversible=reversible,
            rationale=self._join_rationales(proposals),
            evidence={"proposals": [self._proposal_dict(p) for p in proposals]},
            created_by=created_by,
            provenance=provenance,
        )

        for seq, proposal in enumerate(proposals):
            plan.steps.append(
                AIActionStep(
                    seq=seq,
                    action=proposal.action,
                    target_device_id=proposal.target_device_id,
                    params=proposal.params or {},
                    status="pending",
                    idempotency_key=str(uuid.uuid4()),
                    approval_required=requires_step_approval(
                        getattr(proposal, "risk_tier", "")
                    ),
                    max_retries=DEFAULT_MAX_RETRIES,
                )
            )

        self.db.add(plan)
        self.db.commit()
        self.db.refresh(plan)
        return plan

    def claim_for_execution(self, plan_id: str) -> bool:
        """Atomically move an ``approved`` plan to ``executing``.

        Returns ``True`` only for the caller that won the race. This is the
        single-execution guard: a conditional ``UPDATE`` means two concurrent
        Execute requests cannot both queue the plan's commands.
        """
        result = self.db.execute(
            update(AIActionPlan)
            .where(
                AIActionPlan.plan_id == plan_id,
                AIActionPlan.status == "approved",
            )
            .values(status="executing")
        )
        self.db.commit()
        return cast(int, getattr(result, "rowcount", 0)) == 1

    def get_plan(self, plan_id: str) -> Optional[AIActionPlan]:
        """Return a plan by its business ``plan_id``, or ``None``."""
        return self.db.execute(
            select(AIActionPlan).where(AIActionPlan.plan_id == plan_id)
        ).scalar_one_or_none()

    def get_ready_steps(self, plan_id: str) -> List[AIActionStep]:
        """Return steps that are ready to be dispatched.

        A step is ready when its status is ``pending`` or ``approved`` and all
        its dependencies (via ``depends_on_step_id``) have status ``done``.
        """
        plan = self.get_plan(plan_id)
        if plan is None:
            return []
        ready = []
        step_map = {s.step_id: s for s in plan.steps}
        for step in plan.steps:
            if step.status not in ("pending", "approved"):
                continue
            dep_id = getattr(step, "depends_on_step_id", None)
            if dep_id is not None:
                dep = step_map.get(dep_id)
                if dep is None or dep.status != "done":
                    continue
            ready.append(step)
        return ready

    def claim_step_for_dispatch(self, step_id: str) -> bool:
        """Atomically move a ``pending`` step to ``queued``.

        Returns ``True`` only for the caller that won the race.
        """
        result = self.db.execute(
            update(AIActionStep)
            .where(
                AIActionStep.step_id == step_id,
                AIActionStep.status.in_(["pending", "approved"]),
            )
            .values(status="queued")
        )
        self.db.commit()
        return cast(int, getattr(result, "rowcount", 0)) == 1

    def cancel_plan(self, plan_id: str) -> bool:
        """Cancel an executing/approved/pending plan.

        Returns ``True`` if the plan was cancelled.
        """
        result = self.db.execute(
            update(AIActionPlan)
            .where(
                AIActionPlan.plan_id == plan_id,
                AIActionPlan.status.in_(["executing", "approved", "pending_approval"]),
            )
            .values(status="cancelled")
        )
        self.db.commit()
        return cast(int, getattr(result, "rowcount", 0)) == 1

    def plan_summary(
        self,
        *,
        accessible_device_ids: Optional[Iterable[str]] = None,
        created_by: Optional[str] = None,
        days: int = 30,
        include_archived: bool = False,
        os_family: Optional[str] = None,
        paired_only: bool = False,
        recent_status: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Aggregate plan counts by status for cross-session task overview.

        Returns counts per status, total plans, and recent plan list. When
        ``paired_only`` is true, plans targeting an unpaired (or purged) device
        are excluded from ``total``/``by_status``/``recent`` so the overview
        reflects the live fleet. ``needs_approval`` stays unscoped by lifecycle
        so an operator still sees a pending decision on a device they are about
        to unpair.

        ``recent_status`` limits the ``recent`` list to plans in that status
        while keeping ``total``/``by_status`` over the full (scoped) window, so
        a status filter shows the latest matching tasks instead of a client-side
        slice of the global top-N.
        """
        from datetime import datetime, timedelta, timezone

        from homepot.app.schemas.os_capabilities import os_family as _os_family

        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)

        stmt = select(AIActionPlan).where(AIActionPlan.created_at >= cutoff)

        scope_ids: Optional[List[str]] = None
        if accessible_device_ids is not None:
            scope_ids = list(accessible_device_ids)
            if not scope_ids:
                return {
                    "total": 0,
                    "by_status": {},
                    "needs_approval": 0,
                    "recent": [],
                    "period_days": days,
                }
            scoped = select(AIActionStep.plan_id).where(
                AIActionStep.target_device_id.in_(scope_ids)
            )
            stmt = stmt.where(AIActionPlan.plan_id.in_(scoped))

        # OS filter: only plans targeting devices of the given OS family
        if os_family is not None:
            os_device_ids = [
                d.device_id
                for d in self.db.query(Device).all()
                if _os_family(cast(Optional[str], d.os_details)) == os_family
            ]
            if not os_device_ids:
                return {
                    "total": 0,
                    "by_status": {},
                    "needs_approval": 0,
                    "recent": [],
                    "period_days": days,
                }
            # Intersect with accessible device_ids if applicable
            if scope_ids is not None:
                accessible_set = set(scope_ids)
                os_device_ids = [d for d in os_device_ids if d in accessible_set]
                if not os_device_ids:
                    return {
                        "total": 0,
                        "by_status": {},
                        "needs_approval": 0,
                        "recent": [],
                        "period_days": days,
                    }
            os_scoped = select(AIActionStep.plan_id).where(
                AIActionStep.target_device_id.in_(os_device_ids)
            )
            stmt = stmt.where(AIActionPlan.plan_id.in_(os_scoped))

        if created_by is not None:
            stmt = stmt.where(AIActionPlan.created_by == created_by)

        if not include_archived:
            stmt = stmt.where(AIActionPlan.archived_at.is_(None))

        plans = list(self.db.execute(stmt).scalars().all())

        # A plan needs an operator decision when it is pending plan-level
        # approval, or when any of its disruptive steps is awaiting its own
        # per-step approval (the plan may be 'approved'/'executing' but a
        # step gate still blocks it). This count feeds the review badge and is
        # intentionally not filtered by lifecycle state.
        needs_approval = sum(
            1
            for plan in plans
            if str(plan.status) == "pending_approval"
            or any(
                getattr(s, "status", None) == "awaiting_approval" for s in plan.steps
            )
        )

        counted = plans
        if paired_only:
            paired_ids = set(self._paired_device_ids())
            if scope_ids is not None:
                paired_ids &= set(scope_ids)
            counted = [
                plan
                for plan in plans
                if not any(
                    step.target_device_id and step.target_device_id not in paired_ids
                    for step in plan.steps
                )
            ]

        by_status: Dict[str, int] = {}
        for plan in counted:
            status_val = str(plan.status)
            by_status[status_val] = by_status.get(status_val, 0) + 1

        recent_source = counted
        if recent_status is not None:
            recent_source = [p for p in counted if str(p.status) == recent_status]

        recent = [
            {
                "plan_id": p.plan_id,
                "status": p.status,
                "risk_tier": p.risk_tier,
                "created_at": p.created_at.isoformat() if p.created_at else None,
                "updated_at": p.updated_at.isoformat() if p.updated_at else None,
                "settled_at": (
                    _plan_activity_time(p).isoformat()
                    if _plan_activity_time(p) != datetime.min
                    else None
                ),
                "created_by": p.created_by,
                "step_count": len(p.steps),
                "target_device_id": (p.steps[0].target_device_id if p.steps else None),
            }
            for p in sorted(
                recent_source,
                key=lambda p: (_plan_activity_time(p), str(p.plan_id)),
                reverse=True,
            )[:10]
        ]

        return {
            "total": len(counted),
            "by_status": by_status,
            "needs_approval": needs_approval,
            "recent": recent,
            "period_days": days,
        }

    def archive_old_plans(self, days: int = 90) -> int:
        """Soft-archive terminal plans older than ``days``.

        Archived plans are hidden from the default list/summary but retained
        in the database for reliability metrics and audit. Returns the number
        of plans archived.
        """
        from datetime import datetime, timedelta, timezone

        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
        terminal = {
            "succeeded",
            "failed",
            "rolled_back",
            "cancelled",
            "rejected",
            "blocked",
            "expired",
        }
        stmt = (
            update(AIActionPlan)
            .where(
                AIActionPlan.archived_at.is_(None),
                AIActionPlan.status.in_(terminal),
                AIActionPlan.created_at < cutoff,
            )
            .values(archived_at=datetime.now(timezone.utc).replace(tzinfo=None))
        )
        result = self.db.execute(stmt)
        self.db.commit()
        return int(getattr(result, "rowcount", 0) or 0)

    def list_plans(
        self,
        *,
        statuses: Optional[Iterable[str]] = None,
        accessible_device_ids: Optional[Iterable[str]] = None,
        session_id: Optional[str] = None,
        run_id: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        include_archived: bool = False,
    ) -> List[AIActionPlan]:
        """List plans newest-first, optionally filtered by status and scope.

        When ``accessible_device_ids`` is provided (non-admin callers), only
        plans that have at least one step targeting an accessible device are
        returned. v1 plans are single-device, so this is exact; multi-device
        blast-radius scoping arrives with the policy engine in Phase 3.
        ``None`` means "no scope filter" (admin).
        """
        stmt = select(AIActionPlan)
        if statuses is not None:
            status_list = list(statuses)
            if not status_list:
                return []
            stmt = stmt.where(AIActionPlan.status.in_(status_list))

        if session_id is not None:
            stmt = stmt.where(AIActionPlan.investigation_session_id == session_id)
        if run_id is not None:
            stmt = stmt.where(AIActionPlan.investigation_run_id == run_id)

        if not include_archived:
            stmt = stmt.where(AIActionPlan.archived_at.is_(None))

        if accessible_device_ids is not None:
            device_ids = list(accessible_device_ids)
            if not device_ids:
                return []
            scoped = select(AIActionStep.plan_id).where(
                AIActionStep.target_device_id.in_(device_ids)
            )
            stmt = stmt.where(AIActionPlan.plan_id.in_(scoped))

        # Order by the same activity/settled time used by plan_summary so the
        # main proposals list matches the "Recent delegated tasks" ordering
        # (outcome recorded_at -> last step completed_at -> updated_at ->
        # created_at), rather than a coarser updated_at/created_at sort.
        stmt = stmt.options(
            selectinload(AIActionPlan.steps), selectinload(AIActionPlan.outcome)
        )
        plans = list(self.db.execute(stmt).scalars().all())
        # Stable secondary key (plan_id) keeps pagination deterministic when
        # two plans share the same activity time.
        plans.sort(key=lambda p: (_plan_activity_time(p), str(p.plan_id)), reverse=True)
        if offset:
            plans = plans[offset:]
        if limit is not None:
            plans = plans[:limit]
        return plans

    def _paired_device_ids(self) -> List[str]:
        """Return business device_ids whose lifecycle state counts as paired.

        Paired devices are enrolled and still part of the live fleet. Unpaired
        devices are retained for audit/re-enrol but excluded from fleet
        analytics; purged devices have no row at all.
        """
        stmt = select(Device.device_id).where(
            Device.lifecycle_state.in_(PAIRED_LIFECYCLE_STATES)
        )
        return list(self.db.execute(stmt).scalars().all())

    def accessible_device_ids(
        self, accessible_site_pks: Optional[Iterable[int]]
    ) -> Optional[List[str]]:
        """Return business device_ids in the given site PKs.

        ``None`` propagates ``None`` (admin: unscoped). An empty iterable yields
        an empty list (the caller can access no device).
        """
        if accessible_site_pks is None:
            return None
        site_pks = list(accessible_site_pks)
        if not site_pks:
            return []
        stmt = select(Device.device_id).where(Device.site_id.in_(site_pks))
        return list(self.db.execute(stmt).scalars().all())

    def record_decision(
        self,
        plan: AIActionPlan,
        *,
        actor: str,
        decision: str,
        reason: Optional[str] = None,
        device_scope: Optional[Any] = None,
    ) -> AIActionApproval:
        """Record a technician's approve/reject decision and transition the plan.

        The caller must validate that the plan is still ``pending_approval`` and
        that the actor is scoped to every target device; this method only writes
        the approval row and moves the plan's status.
        """
        if decision not in ("approved", "rejected"):
            raise ValueError(f"Invalid decision: {decision!r}")

        approval = AIActionApproval(
            plan_id=plan.plan_id,
            actor=actor,
            decision=decision,
            reason=reason,
            device_scope=device_scope,
        )
        plan.status = decision  # type: ignore[assignment]
        self.db.add(approval)
        self.db.commit()
        self.db.refresh(approval)
        return approval

    @staticmethod
    def _join_rationales(proposals: List[Any]) -> Optional[str]:
        """Combine per-proposal rationales into the plan-level rationale."""
        parts = [p.rationale for p in proposals if getattr(p, "rationale", None)]
        return "\n".join(parts) if parts else None

    @staticmethod
    def _proposal_dict(proposal: Any) -> dict:
        """Serializable snapshot of a proposal for the plan's evidence field."""
        return {
            "action": proposal.action,
            "target_device_id": proposal.target_device_id,
            "params": proposal.params or {},
            "rationale": proposal.rationale,
            "risk_tier": getattr(proposal, "risk_tier", None),
            "reversible": getattr(proposal, "reversible", None),
        }
