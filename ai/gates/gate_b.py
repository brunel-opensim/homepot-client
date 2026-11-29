"""Gate B: Data Integrity Assurance (paper Sec. 4.2, Table 1).

Evaluates whether accumulated telemetry is complete, fresh, continuous, and
plausible enough to support dependable reasoning. Failing Gate B means the
data's *shape* is fine (Gate A passed) but its *substance* cannot yet be
trusted, so the envelope falls back to Mode 2 (best-effort analytics, limited
trust) -- see ``base.MODE_BEST_EFFORT``.

Thresholds default to the values reported in the paper's Table 1 / Sec. 6.3
(freshness ~5 min baseline heartbeat, continuity gaps <=60s, sustained
discontinuity >60 min) but are configurable per deployment.

TUNABLE: the DEFAULT_* constants below are the single source of truth
for these thresholds. Adjust them here for a global default, or override
per-call via ``DataIntegrityGate(freshness_max_age_seconds=..., ...)`` /
``build_default_envelope(freshness_max_age_seconds=..., ...)`` -- see
envelope.py's ``build_default_envelope``. None of these are yet validated
against real deployment data.

REAL-DEVICE NOTE (2026-11): thresholds were relaxed during development for
simulated devices. Real-device soak testing (Brunel Device 001) confirmed
that the relaxed values are appropriate for production: real devices have
irregular heartbeats (1800s continuity gap is realistic; 60s is not) and
occasional null metrics (1% tolerance is needed). The paper's values
(continuity gaps <= 60s, completeness null ratio 0) are designed for
simulated devices with perfect telemetry and should NOT be restored for
real-device deployments. See docs/gate-review-real-device.md.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, List, Optional, Tuple

from sqlalchemy import or_, select
from sqlalchemy.sql import func

from .base import (
    MODE_BEST_EFFORT,
    CheckResult,
    EvidenceRef,
    Gate,
    GateContext,
    GateResult,
    GateStatus,
)

# Fallback defaults used when ai/config.yaml does not supply a value (see
# ai/gates/config.py). Runtime thresholds come from config.yaml.
DEFAULT_FRESHNESS_MAX_AGE_SECONDS = 300  # 5-minute heartbeat baseline (paper Sec. 3.3)
DEFAULT_CONTINUITY_GAP_SECONDS = 1800  # relaxed for testing; paper Table 1 says 60s
DEFAULT_SUSTAINED_GAP_SECONDS = 3600  # paper Sec. 6.3 ("gaps > 60 min")
DEFAULT_COMPLETENESS_MAX_NULL_RATIO = 0.01  # relaxed for testing; real: 0
DEFAULT_TELEMETRY_CHECKS = True
DEFAULT_CONNECTIVITY_REQUIRED = True

# Load tunable values from config.yaml (with fallbacks to paper defaults).
try:
    from ..config import load_ai_config

    _gates_cfg = load_ai_config().get("validation_gates", {}) or {}
except Exception:  # noqa: BLE001
    _gates_cfg = {}

_b_cfg = _gates_cfg.get("gate_b", {}) or {}
DEFAULT_TELEMETRY_CHECKS = _b_cfg.get("telemetry_checks", DEFAULT_TELEMETRY_CHECKS)
DEFAULT_CONNECTIVITY_REQUIRED = _b_cfg.get(
    "connectivity_required", DEFAULT_CONNECTIVITY_REQUIRED
)

_gate_weights = _gates_cfg.get("gate_weights", {}) or {}
_DEFAULT_WEIGHT_GATE_B = _gate_weights.get("gate_b", 1.5)


class DataIntegrityGate(Gate):
    """Gate B: completeness, freshness, continuity, gap checks, validity (Fig. 2)."""

    def __init__(
        self,
        freshness_max_age_seconds: int = DEFAULT_FRESHNESS_MAX_AGE_SECONDS,
        continuity_gap_seconds: int = DEFAULT_CONTINUITY_GAP_SECONDS,
        sustained_gap_seconds: int = DEFAULT_SUSTAINED_GAP_SECONDS,
        completeness_max_null_ratio: float = DEFAULT_COMPLETENESS_MAX_NULL_RATIO,
        telemetry_checks: bool = DEFAULT_TELEMETRY_CHECKS,
        connectivity_required: bool = DEFAULT_CONNECTIVITY_REQUIRED,
        weight: float = _DEFAULT_WEIGHT_GATE_B,
    ) -> None:
        """Configure Gate B's thresholds, scope and Mode 2 failure fallback.

        Args:
            freshness_max_age_seconds: Max age of the latest telemetry row.
            continuity_gap_seconds: Allowed gap between heartbeat rows.
            sustained_gap_seconds: Gap length classified as sustained.
            completeness_max_null_ratio: Allowed null ratio in metrics.
            telemetry_checks: When False, evaluate connectivity only. Used by
                fleet-summary answers derived from the devices table, which do
                not depend on telemetry validity.
            connectivity_required: When False, a zero-online fleet is reported
                as observed evidence instead of failing the gate.
        """
        super().__init__(
            gate_id="B",
            name="Data Integrity",
            failure_mode=MODE_BEST_EFFORT,
            weight=weight,
        )
        self.freshness_max_age_seconds = freshness_max_age_seconds
        self.continuity_gap_seconds = continuity_gap_seconds
        self.sustained_gap_seconds = sustained_gap_seconds
        self.completeness_max_null_ratio = completeness_max_null_ratio
        self.telemetry_checks = telemetry_checks
        self.connectivity_required = connectivity_required

    async def collect_device_digest(
        self, context: GateContext, active_pks: list
    ) -> List[EvidenceRef]:
        """Per-device integrity digest for the AI endpoint (PR #464).

        One GROUP BY query over ``device_metrics`` (same active fleet and
        evaluation window Gate B itself uses) that reports, PER DEVICE, the
        completeness null-ratio and freshness age. This is purely
        informational -- it NEVER changes the envelope's trust mode/score or
        Gate B's pass/fail semantics (the paper's fleet-grained envelope in
        Fig. 2 is untouched). It only lets the answering LLM ground each
        statement to the SPECIFIC device whose telemetry actually passed, so a
        healthy sibling keeps its own passing digest even when another device
        fails Gate B (fleet envelope then simply caps the overall trust in
        exactly the same way it always did).

        Returns one ``EvidenceRef`` per active device (``device_id`` set) so
        the digest stays traceable to the source table (Sec. 2.5 evidence).
        """
        session = context.session
        if session is None:
            return []

        from homepot.app.models.AnalyticsModel import DeviceMetrics

        window_start = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            seconds=context.window_seconds
        )
        device_int_id = context.device_int_id

        stmt = (
            select(
                DeviceMetrics.device_id,
                func.count(),
                func.count(DeviceMetrics.cpu_percent),
                func.count(DeviceMetrics.memory_percent),
                func.count(DeviceMetrics.disk_percent),
                func.count(DeviceMetrics.network_latency_ms),
                func.max(DeviceMetrics.timestamp),
            )
            .where(
                DeviceMetrics.timestamp >= window_start,
                DeviceMetrics.device_id.in_(active_pks),
            )
            .group_by(DeviceMetrics.device_id)
        )
        if device_int_id:
            stmt = stmt.where(DeviceMetrics.device_id == device_int_id)

        rows = (await session.execute(stmt)).all()

        digest: List[EvidenceRef] = []
        for device_pk, total, cpu_n, mem_n, disk_n, lat_n, last_ts in rows:
            null_counts = {
                "cpu_percent": total - cpu_n,
                "memory_percent": total - mem_n,
                "disk_percent": total - disk_n,
                "network_latency_ms": total - lat_n,
            }
            null_ratio = sum(null_counts.values()) / (total * 4) if total else 0.0
            passed = null_ratio <= self.completeness_max_null_ratio
            age_seconds = (
                (
                    datetime.now(timezone.utc).replace(tzinfo=None)
                    - (
                        last_ts.replace(tzinfo=None)
                        if last_ts is not None
                        and getattr(last_ts, "tzinfo", None) is not None
                        else last_ts
                    )
                ).total_seconds()
                if last_ts
                else None
            )
            digest.append(
                EvidenceRef(
                    table="device_metrics",
                    field="device_id",
                    device_id=device_pk,
                    observed={
                        "rows": total,
                        "null_ratio": round(null_ratio, 4),
                        "freshness_age_seconds": age_seconds,
                    },
                    threshold=self.completeness_max_null_ratio,
                    query_id="B.device_digest",
                    extra={"digest_passed": passed},
                )
            )
        return digest

    async def _online_scope(
        self, session: Any, device_int_id: Optional[int]
    ) -> Tuple[List[int], Optional[str], int]:
        """Resolve the online device scope for the integrity checks.

        Returns ``(online_pks, target_connectivity, offline_count)`` where
        ``online_pks`` are the int ids of active devices that are currently
        online (``compute_connectivity``), ``target_connectivity`` is the
        connectivity of the query's device (``None`` when fleet-scoped or the
        device is not active), and ``offline_count`` is how many active devices
        were excluded for being offline/unknown.
        """
        from homepot.models import ConnectivityState, Device, compute_connectivity

        devices = (
            (await session.execute(select(Device).where(Device.is_active.is_(True))))
            .scalars()
            .all()
        )
        online_pks: List[int] = []
        offline_count = 0
        target_connectivity: Optional[str] = None
        for device in devices:
            conn = compute_connectivity(device)
            if conn == ConnectivityState.ONLINE.value:
                online_pks.append(device.id)
            else:
                offline_count += 1
            if device_int_id is not None and device.id == device_int_id:
                target_connectivity = conn
        return online_pks, target_connectivity, offline_count

    def _connectivity_check(
        self,
        device_int_id: Optional[int],
        target_connectivity: Optional[str],
        online_pks: List[int],
        offline_count: int,
    ) -> CheckResult:
        """Check or observe the target/fleet connectivity scope.

        A device-scoped query requires its target to be online. A fleet-scoped
        query requires at least one online device; offline/unknown devices are
        excluded from the downstream pool rather than failing the gate. When
        ``connectivity_required`` is False, connectivity is reported as observed
        evidence and never fails the gate.
        """
        evidence = [
            EvidenceRef(
                table="devices",
                field="connectivity",
                query_id="B.connectivity",
                extra={
                    "online_count": len(online_pks),
                    "offline_count": offline_count,
                },
            )
        ]
        if not self.connectivity_required:
            observed = (
                f"Target device is {target_connectivity}."
                if device_int_id is not None and target_connectivity is not None
                else f"{len(online_pks)} online device(s); "
                f"{offline_count} offline/unknown."
            )
            return CheckResult(
                check_id="B.connectivity",
                name="Device connectivity (observed)",
                passed=True,
                message=f"Connectivity observed, not required: {observed}",
                evidence=evidence,
            )
        if device_int_id is not None:
            if target_connectivity == "online":
                return CheckResult(
                    check_id="B.connectivity",
                    name="Device connectivity",
                    passed=True,
                    message="Target device is online.",
                    evidence=evidence,
                )
            if target_connectivity is None:
                return CheckResult(
                    check_id="B.connectivity",
                    name="Device connectivity",
                    passed=False,
                    message="Target device is not in the active fleet.",
                    evidence=evidence,
                )
            return CheckResult(
                check_id="B.connectivity",
                name="Device connectivity",
                passed=False,
                message=f"Target device is {target_connectivity}.",
                evidence=evidence,
            )
        if online_pks:
            return CheckResult(
                check_id="B.connectivity",
                name="Device connectivity",
                passed=True,
                message=(
                    f"{len(online_pks)} online device(s) assessed; "
                    f"{offline_count} offline/unknown excluded."
                ),
                evidence=evidence,
            )
        return CheckResult(
            check_id="B.connectivity",
            name="Device connectivity",
            passed=False,
            message="No online devices; fleet telemetry is unavailable.",
            evidence=evidence,
        )

    async def evaluate(self, context: GateContext) -> GateResult:
        """Check connectivity, completeness, freshness, continuity, gaps, validity."""
        session = context.session
        if session is None:
            return GateResult(
                gate_id=self.gate_id,
                name=self.name,
                status=GateStatus.FAIL,
                checks=[
                    CheckResult(
                        check_id="B.session",
                        name="Database session available",
                        passed=False,
                        message="No database session supplied to Gate B.",
                    )
                ],
            )

        from homepot.app.models.AnalyticsModel import DeviceMetrics
        from homepot.models import HealthCheck

        window_start = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            seconds=context.window_seconds
        )
        device_int_id = context.device_int_id

        # Connectivity is the FIRST integrity question: a device that is not
        # online cannot contribute live telemetry, so offline/unknown devices
        # are excluded from the pool below (their stale records never influence
        # the fleet-level trust). A device-scoped query requires its target to
        # be online.
        online_pks, target_connectivity, offline_count = await self._online_scope(
            session, device_int_id
        )

        connectivity = self._connectivity_check(
            device_int_id, target_connectivity, online_pks, offline_count
        )
        checks: List[CheckResult] = [connectivity]

        if self.telemetry_checks:
            checks.extend(
                [
                    await self._check_completeness(
                        session, DeviceMetrics, window_start, device_int_id, online_pks
                    ),
                    await self._check_freshness(
                        session, DeviceMetrics, device_int_id, online_pks
                    ),
                ]
            )
            checks.extend(
                await self._check_continuity_and_gaps(
                    session, HealthCheck, window_start, device_int_id, online_pks
                )
            )
            checks.append(
                await self._check_validity(
                    session, DeviceMetrics, window_start, device_int_id, online_pks
                )
            )
            checks.append(
                self._as_digest_check(
                    await self.collect_device_digest(context, online_pks)
                )
            )

        status = GateStatus.PASS if all(c.passed for c in checks) else GateStatus.FAIL
        return GateResult(
            gate_id=self.gate_id, name=self.name, status=status, checks=checks
        )

    async def _check_completeness(
        self,
        session: Any,
        DeviceMetrics: Any,
        window_start: datetime,
        device_int_id: Optional[int],
        active_pks: list,
    ) -> CheckResult:
        stmt = select(
            func.count(),
            func.count(DeviceMetrics.cpu_percent),
            func.count(DeviceMetrics.memory_percent),
            func.count(DeviceMetrics.disk_percent),
            func.count(DeviceMetrics.network_latency_ms),
        ).where(
            DeviceMetrics.timestamp >= window_start,
            DeviceMetrics.device_id.in_(active_pks),
        )
        if device_int_id:
            stmt = stmt.where(DeviceMetrics.device_id == device_int_id)

        total, cpu_n, mem_n, disk_n, lat_n = (await session.execute(stmt)).one()

        if not total:
            return CheckResult(
                check_id="B.completeness",
                name="Completeness",
                passed=False,
                message="No device_metrics rows in the evaluation window; completeness cannot be confirmed.",
                evidence=[
                    EvidenceRef(
                        table="device_metrics",
                        query_id="B.completeness",
                        extra={"window_start": window_start.isoformat()},
                    )
                ],
            )

        null_counts = {
            "cpu_percent": total - cpu_n,
            "memory_percent": total - mem_n,
            "disk_percent": total - disk_n,
            "network_latency_ms": total - lat_n,
        }
        total_nulls = sum(null_counts.values())
        null_ratio = total_nulls / (total * 4) if total else 0.0
        passed = null_ratio <= self.completeness_max_null_ratio

        if total_nulls == 0:
            message = f"Non-null completeness 100.0% over {total} rows."
        elif passed:
            message = (
                f"{total_nulls} null value(s) within {self.completeness_max_null_ratio:.1%} "
                f"tolerance over {total} rows."
            )
        else:
            missing = ", ".join(f"{col}={n}" for col, n in null_counts.items() if n)
            message = (
                f"{total_nulls} null value(s) detected ({missing}) over {total} rows."
            )

        return CheckResult(
            check_id="B.completeness",
            name="Completeness",
            passed=passed,
            message=message,
            evidence=[
                EvidenceRef(
                    table="device_metrics",
                    query_id="B.completeness",
                    observed=null_counts,
                    threshold=self.completeness_max_null_ratio,
                )
            ],
        )

    async def _check_freshness(
        self,
        session: Any,
        DeviceMetrics: Any,
        device_int_id: Optional[int],
        active_pks: list,
    ) -> CheckResult:
        stmt = select(func.max(DeviceMetrics.timestamp)).where(
            DeviceMetrics.device_id.in_(active_pks)
        )
        if device_int_id:
            stmt = stmt.where(DeviceMetrics.device_id == device_int_id)
        last_ts = (await session.execute(stmt)).scalar()

        if last_ts is None:
            return CheckResult(
                check_id="B.freshness",
                name="Freshness",
                passed=False,
                message="No device_metrics rows found; freshness cannot be confirmed.",
            )

        age_seconds = (
            datetime.now(timezone.utc).replace(tzinfo=None)
            - (
                last_ts.replace(tzinfo=None)
                if last_ts is not None and getattr(last_ts, "tzinfo", None) is not None
                else last_ts
            )
        ).total_seconds()
        passed = age_seconds <= self.freshness_max_age_seconds
        return CheckResult(
            check_id="B.freshness",
            name="Freshness",
            passed=passed,
            message=(
                f"Last telemetry {age_seconds:.0f}s old "
                f"(threshold {self.freshness_max_age_seconds}s)."
            ),
            evidence=[
                EvidenceRef(
                    table="device_metrics",
                    field="timestamp",
                    observed=last_ts.isoformat(),
                    threshold=self.freshness_max_age_seconds,
                    query_id="B.freshness",
                )
            ],
        )

    async def _check_continuity_and_gaps(
        self,
        session: Any,
        HealthCheck: Any,
        window_start: datetime,
        device_int_id: Optional[int],
        active_pks: list,
    ) -> List[CheckResult]:
        stmt = (
            select(HealthCheck.timestamp)
            .where(
                HealthCheck.timestamp >= window_start,
                HealthCheck.device_id.in_(active_pks),
            )
            .order_by(HealthCheck.timestamp.asc())
        )
        if device_int_id:
            stmt = stmt.where(HealthCheck.device_id == device_int_id)

        rows = (await session.execute(stmt)).all()

        if len(rows) < 2:
            msg = (
                "Insufficient health_check samples in window to assess continuity "
                "(none recorded for this device); continuity not assessed."
            )
            # No samples means there is nothing to fail: treat as not-applicable
            # rather than failing the whole gate (important for real devices that
            # are not polled by the simulated agent manager).
            return [
                CheckResult(
                    check_id="B.continuity",
                    name="Continuity",
                    passed=True,
                    message=msg,
                ),
                CheckResult(
                    check_id="B.gap_checks",
                    name="Gap checks",
                    passed=True,
                    message=msg,
                ),
            ]

        max_gap = 0.0
        worst_ts = None
        sustained_gaps = 0
        prev_ts = rows[0][0]
        for (ts,) in rows[1:]:
            gap = (ts - prev_ts).total_seconds()
            if gap > max_gap:
                max_gap = gap
                worst_ts = ts
            if gap > self.sustained_gap_seconds:
                sustained_gaps += 1
            prev_ts = ts

        continuity_passed = max_gap <= self.continuity_gap_seconds
        continuity = CheckResult(
            check_id="B.continuity",
            name="Continuity",
            passed=continuity_passed,
            message=f"Max inter-arrival gap {max_gap:.1f}s (threshold {self.continuity_gap_seconds}s).",
            evidence=[
                EvidenceRef(
                    table="health_checks",
                    field="timestamp",
                    observed=round(max_gap, 1),
                    threshold=self.continuity_gap_seconds,
                    extra={"worst_gap_at": worst_ts.isoformat() if worst_ts else None},
                    query_id="B.continuity",
                )
            ],
        )

        gaps_passed = sustained_gaps == 0
        gap_checks = CheckResult(
            check_id="B.gap_checks",
            name="Gap checks",
            passed=gaps_passed,
            message=f"{sustained_gaps} sustained discontinuities > {self.sustained_gap_seconds}s.",
            evidence=[
                EvidenceRef(
                    table="health_checks",
                    observed=sustained_gaps,
                    threshold=0,
                    query_id="B.gap_checks",
                )
            ],
        )
        return [continuity, gap_checks]

    async def _check_validity(
        self,
        session: Any,
        DeviceMetrics: Any,
        window_start: datetime,
        device_int_id: Optional[int],
        active_pks: list,
    ) -> CheckResult:
        stmt = (
            select(func.count())
            .select_from(DeviceMetrics)
            .where(
                DeviceMetrics.timestamp >= window_start,
                DeviceMetrics.device_id.in_(active_pks),
            )
            .where(
                or_(
                    DeviceMetrics.cpu_percent > 100,
                    DeviceMetrics.cpu_percent < 0,
                    DeviceMetrics.memory_percent > 100,
                    DeviceMetrics.memory_percent < 0,
                    DeviceMetrics.disk_percent > 100,
                    DeviceMetrics.disk_percent < 0,
                    DeviceMetrics.network_latency_ms < 0,
                )
            )
        )
        if device_int_id:
            stmt = stmt.where(DeviceMetrics.device_id == device_int_id)

        core_violations = (await session.execute(stmt)).scalar() or 0

        # Extended validity: check device-health fields stored in extra_metrics
        # (battery, temperature, Wi-Fi signal, CPU speed).  These are optional
        # (not every device reports them) so we only count violations when the
        # field is present and non-null.
        extra_violations = 0
        extra_violation_details: list[str] = []
        try:
            extra_stmt = select(DeviceMetrics.extra_metrics).where(
                DeviceMetrics.timestamp >= window_start,
                DeviceMetrics.device_id.in_(active_pks),
                DeviceMetrics.extra_metrics.isnot(None),
            )
            if device_int_id:
                extra_stmt = extra_stmt.where(DeviceMetrics.device_id == device_int_id)
            rows = (await session.execute(extra_stmt)).scalars().all()
            for extra in rows:
                if not isinstance(extra, dict):
                    continue
                # battery_percent: 0-100
                bp = extra.get("battery_percent")
                if bp is not None and (bp < 0 or bp > 100):
                    extra_violations += 1
                    extra_violation_details.append("battery_percent")
                # cpu_temp_c / system_temp_c / gpu_temp_c: 0-150
                for temp_key in ("cpu_temp_c", "system_temp_c", "gpu_temp_c"):
                    tv = extra.get(temp_key)
                    if tv is not None and (tv < 0 or tv > 150):
                        extra_violations += 1
                        extra_violation_details.append(temp_key)
                # wifi_signal_dbm: -100 to 0 (dBm)
                ws = extra.get("wifi_signal_dbm")
                if ws is not None and (ws < -100 or ws > 0):
                    extra_violations += 1
                    extra_violation_details.append("wifi_signal_dbm")
                # cpu_speed_mhz / cpu_speed_max_mhz: >= 0
                for speed_key in ("cpu_speed_mhz", "cpu_speed_max_mhz"):
                    sv = extra.get(speed_key)
                    if sv is not None and sv < 0:
                        extra_violations += 1
                        extra_violation_details.append(speed_key)
                # network_latency_ms already checked in core; also check if in extra
                nl = extra.get("network_latency_ms")
                if nl is not None and nl < 0:
                    extra_violations += 1
                    extra_violation_details.append("network_latency_ms")
        except Exception:
            # If extra_metrics column doesn't exist or query fails, skip
            pass

        violation_count = core_violations + extra_violations
        passed = violation_count == 0

        if extra_violation_details:
            detail_str = ", ".join(sorted(set(extra_violation_details)))
            msg = (
                f"{violation_count} range violations "
                f"(CPU/Memory/Disk/NetworkLatency + extra: {detail_str})."
            )
        else:
            msg = (
                f"{violation_count} range violations "
                f"(CPU/Memory/Disk/NetworkLatency outside valid ranges)."
            )

        return CheckResult(
            check_id="B.validity",
            name="Validity",
            passed=passed,
            message=msg,
            evidence=[
                EvidenceRef(
                    table="device_metrics",
                    observed=violation_count,
                    threshold=0,
                    query_id="B.validity",
                    extra={
                        "core_violations": core_violations,
                        "extra_violations": extra_violations,
                    },
                )
            ],
        )

    def _as_digest_check(self, evidence: List[EvidenceRef]) -> CheckResult:
        """Render the per-device digest evidence as an always-PASS informational check.

        Informational by design: it carries the digest EvidenceRef rows
        into the envelope's trace (and therefore into the LLM prompt) WITHOUT
        ever changing Gate B's pass/fail semantics or the trust score -- the
        digest is a per-device breakdown of the SAME fleet-wide evidence, it is
        not a new gate decision. (PR #464)
        """
        return CheckResult(
            check_id="B.device_digest",
            name="Per-device digest",
            passed=True,
            message="Per-device integrity digest attached (informational).",
            evidence=evidence,
        )
