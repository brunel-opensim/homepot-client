import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Loader2,
  Sparkles,
  CheckCircle,
  XCircle,
  ShieldAlert,
  Clock,
  Cpu,
  PlayCircle,
  Activity,
} from 'lucide-react';
import api, { apiHelpers } from '@/services/api';
import { apiUrl } from '@/config/api';
import {
  AI_PROPOSALS_NO_STREAM_POLL_MS,
  AI_PROPOSALS_POLL_MS,
  AI_PROPOSALS_STREAM_FALLBACK_MS,
} from '@/config/polling';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Toast } from '@/components/ui/Toast';
import AIStatusBadge from './AIStatusBadge';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import AIReliabilityPanel from './AIReliabilityPanel';

const PAGE_SIZE_DEFAULT = 100;
const PAGE_SIZE_SUCCEEDED = 20;

const TERMINAL_PLAN_STATUSES = new Set([
  'succeeded',
  'failed',
  'rolled_back',
  'blocked',
  'cancelled',
  'rejected',
  'expired',
]);

function pageSizeForFilter(statusFilter) {
  return statusFilter === 'succeeded' ? PAGE_SIZE_SUCCEEDED : PAGE_SIZE_DEFAULT;
}

function mergeUniquePlans(previous, incoming) {
  const seen = new Set(previous.map((plan) => plan.plan_id));
  const appended = incoming.filter((plan) => !seen.has(plan.plan_id));
  return appended.length ? [...previous, ...appended] : previous;
}

function parsePlanStreamEvent(event) {
  try {
    const data = JSON.parse(event.data);
    return data && data.plan_id ? data : null;
  } catch {
    return null;
  }
}

function applyPlanUpdate(previous, data, filter) {
  const index = previous.findIndex((plan) => plan.plan_id === data.plan_id);
  if (index < 0) {
    if (filter && data.status !== filter) return previous;
    return [data, ...previous];
  }
  if (filter && data.status !== filter) {
    return previous.filter((plan) => plan.plan_id !== data.plan_id);
  }
  // Only reorder on an actual status transition (e.g. a plan just succeeding).
  // The SSE initial burst emits every plan; reordering every emission would
  // reverse the REST-loaded order.
  if (previous[index].status !== data.status) {
    return [data, ...previous.filter((plan) => plan.plan_id !== data.plan_id)];
  }
  const next = [...previous];
  next[index] = data;
  return next;
}

function notifyPlanUpdated(data) {
  try {
    window.dispatchEvent(new CustomEvent('ai:plan-updated', { detail: data }));
  } catch {
    // ignore
  }
}

function pollWhenVisible(fetchPlans, busyPlan, intervalMs) {
  return setInterval(() => {
    if (document.visibilityState === 'visible' && !busyPlan) {
      fetchPlans();
    }
  }, intervalMs);
}

function processStreamPlan(data, context) {
  // SSE is the freshest source. Invalidate any REST request already in flight
  // so a slower list response cannot overwrite this update.
  context.fetchRequestIdRef.current += 1;
  // The stale request's finally is skipped, so clear the initial loading state
  // here or the SSE-provided plan would stay hidden.
  context.initialLoadRef.current = false;
  context.setLoading(false);
  context.setPlans((previous) => applyPlanUpdate(previous, data, context.statusFilterRef.current));
  notifyPlanUpdated(data);
  if (context.executingPlanId === data.plan_id && TERMINAL_PLAN_STATUSES.has(data.status)) {
    context.fetchPlans();
    context.setExecutingPlanId(null);
  }
}

function useProposalStream({
  fetchPlans,
  busyPlan,
  executingPlanId,
  statusFilterRef,
  fetchRequestIdRef,
  initialLoadRef,
  setLoading,
  setPlans,
  setExecutingPlanId,
}) {
  useEffect(() => {
    const context = {
      fetchPlans,
      executingPlanId,
      statusFilterRef,
      fetchRequestIdRef,
      initialLoadRef,
      setLoading,
      setPlans,
      setExecutingPlanId,
    };
    if (typeof EventSource === 'undefined') {
      // jsdom / non-browser environment: fall back to polling.
      const interval = pollWhenVisible(fetchPlans, busyPlan, AI_PROPOSALS_NO_STREAM_POLL_MS);
      return () => clearInterval(interval);
    }
    const es = new EventSource(apiUrl('/ai/action-plans/stream'));
    es.addEventListener('plan', (event) => {
      const data = parsePlanStreamEvent(event);
      if (data) processStreamPlan(data, context);
    });
    es.onerror = () => {
      // EventSource auto-reconnects; nothing to do here.
    };
    const fallback = pollWhenVisible(fetchPlans, busyPlan, AI_PROPOSALS_STREAM_FALLBACK_MS);
    return () => {
      es.close();
      clearInterval(fallback);
    };
  }, [
    fetchPlans,
    busyPlan,
    executingPlanId,
    statusFilterRef,
    fetchRequestIdRef,
    initialLoadRef,
    setLoading,
    setPlans,
    setExecutingPlanId,
  ]);
}

function stepApproveTitle(target) {
  return target ? `Approve step ${target.step.seq + 1}` : 'Approve step';
}

function stepApproveDescription(target) {
  if (!target) return '';
  return `${target.step.action} → ${target.step.target_device_id}. Later steps still need their own approval.`;
}

function stepApproveLoading(busyPlan, target) {
  return busyPlan === (target ? target.planId : null);
}

function ProposalConfirmDialogs({
  approveTarget,
  rejectTarget,
  rejectReason,
  executeTarget,
  executeAndWaitTarget,
  stepApproveTarget,
  busyPlan,
  onCloseApprove,
  onConfirmApprove,
  onCloseReject,
  onConfirmReject,
  onRejectReasonChange,
  onCloseExecute,
  onConfirmExecute,
  onCloseExecuteAndWait,
  onConfirmExecuteAndWait,
  onCloseStepApprove,
  onConfirmApproveStep,
}) {
  return (
    <>
      <ConfirmDialog
        open={Boolean(approveTarget)}
        onClose={onCloseApprove}
        onConfirm={onConfirmApprove}
        title="Approve AI action plan"
        description="This records your approval decision. Nothing is executed until you click Execute."
        confirmLabel="Approve"
        confirmClassName="bg-teal-600 text-white hover:bg-teal-700"
        loading={busyPlan === approveTarget}
      />
      <ConfirmDialog
        open={Boolean(rejectTarget)}
        onClose={onCloseReject}
        onConfirm={onConfirmReject}
        title="Reject AI action plan"
        description="Reject this proposal and record your reason (optional)."
        confirmLabel="Reject"
        confirmClassName="bg-red-600 text-white hover:bg-red-700"
        loading={busyPlan === rejectTarget}
        showReason
        reason={rejectReason}
        onReasonChange={onRejectReasonChange}
      />
      <ConfirmDialog
        open={Boolean(executeTarget)}
        onClose={onCloseExecute}
        onConfirm={onConfirmExecute}
        title="Execute AI action plan"
        description="Device commands will be queued and run on the devices."
        confirmLabel="Execute"
        confirmClassName="bg-indigo-600 text-white hover:bg-indigo-700"
        loading={busyPlan === executeTarget}
      />
      <ConfirmDialog
        open={Boolean(executeAndWaitTarget)}
        onClose={onCloseExecuteAndWait}
        onConfirm={onConfirmExecuteAndWait}
        title="Execute and wait"
        description="Device commands will be queued and the plan will be polled until it finishes or times out."
        confirmLabel="Execute & wait"
        confirmClassName="bg-emerald-600 text-white hover:bg-emerald-700"
        loading={busyPlan === executeAndWaitTarget}
      />
      <ConfirmDialog
        open={Boolean(stepApproveTarget)}
        onClose={onCloseStepApprove}
        onConfirm={onConfirmApproveStep}
        title={stepApproveTitle(stepApproveTarget)}
        description={stepApproveDescription(stepApproveTarget)}
        confirmLabel="Approve step"
        confirmClassName="bg-teal-600 text-white hover:bg-teal-700"
        loading={stepApproveLoading(busyPlan, stepApproveTarget)}
      />
    </>
  );
}

export default function AIProposalsList() {
  const [searchParams] = useSearchParams();
  // A `plan` query param deep-links from the Ask AI proposal card to the
  // specific proposal. When present, show all statuses and highlight the plan.
  const highlightPlanId = searchParams.get('plan');
  const [plans, setPlans] = useState([]);
  const [statusFilter, setStatusFilter] = useState(highlightPlanId ? '' : 'pending_approval');
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [nextOffset, setNextOffset] = useState(0);
  const [busyPlan, setBusyPlan] = useState(null);
  const [toast, setToast] = useState(null);
  const [toastKey, setToastKey] = useState(0);
  const statusFilterRef = useRef(statusFilter);
  useEffect(() => {
    statusFilterRef.current = statusFilter;
  }, [statusFilter]);
  const fetchRequestIdRef = useRef(0);
  const initialLoadRef = useRef(true);
  const highlightedRef = useRef(null);
  const [approveTarget, setApproveTarget] = useState(null);
  const [rejectTarget, setRejectTarget] = useState(null);
  const [rejectReason, setRejectReason] = useState('');
  const [executeTarget, setExecuteTarget] = useState(null);
  const [executeAndWaitTarget, setExecuteAndWaitTarget] = useState(null);
  const [stepApproveTarget, setStepApproveTarget] = useState(null);
  const [executingPlanId, setExecutingPlanId] = useState(null);

  const fetchPlans = useCallback(async () => {
    const requestId = ++fetchRequestIdRef.current;
    const limit = pageSizeForFilter(statusFilter);
    try {
      // Only show the full loading spinner on the very first load; subsequent
      // refreshes (including auto-refresh) keep the current list visible to
      // avoid flicker of the empty/loading state.
      if (initialLoadRef.current) setLoading(true);
      setLoadingMore(false);
      const data = await api.aiProposals.list(statusFilter || null, limit, 0);
      // Ignore stale responses from earlier filters/requests.
      if (requestId !== fetchRequestIdRef.current) return;
      const nextPlans = data.plans || [];
      setPlans(nextPlans);
      setNextOffset(nextPlans.length);
      setHasMore(nextPlans.length === limit);
    } catch (err) {
      if (requestId !== fetchRequestIdRef.current) return;
      console.error('Failed to load AI action plans:', err);
      setToast({ type: 'error', message: apiHelpers.formatError(err) });
    } finally {
      if (requestId === fetchRequestIdRef.current) {
        setLoading(false);
        initialLoadRef.current = false;
      }
    }
  }, [statusFilter]);

  async function loadMorePlansImpl() {
    if (loadingMore || !hasMore) return;
    const requestId = fetchRequestIdRef.current;
    const limit = pageSizeForFilter(statusFilter);
    try {
      setLoadingMore(true);
      const data = await api.aiProposals.list(statusFilter || null, limit, nextOffset);
      // If a reset/refresh happened while loading more, ignore this page.
      if (requestId !== fetchRequestIdRef.current || statusFilter !== statusFilterRef.current)
        return;
      const morePlans = data.plans || [];
      setPlans((prev) => mergeUniquePlans(prev, morePlans));
      setNextOffset((prev) => prev + morePlans.length);
      setHasMore(morePlans.length === limit);
    } catch (err) {
      if (requestId !== fetchRequestIdRef.current) return;
      console.error('Failed to load more AI action plans:', err);
      setToast({ type: 'error', message: apiHelpers.formatError(err) });
    } finally {
      if (requestId === fetchRequestIdRef.current) {
        setLoadingMore(false);
      }
    }
  }

  const loadMorePlans = useCallback(loadMorePlansImpl, [
    statusFilter,
    nextOffset,
    hasMore,
    loadingMore,
  ]);

  useEffect(() => {
    fetchPlans();
  }, [fetchPlans]);

  // Deep-link highlight: scroll the referenced plan into view once it loads.
  useEffect(() => {
    if (highlightPlanId && highlightedRef.current) {
      highlightedRef.current.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, [highlightPlanId, plans]);

  // Single auto-refresh timer for the whole page: refreshes both the plan
  // list and the reliability panel together every AI_PROPOSALS_POLL_MS
  // (60 s by default) while visible.
  useEffect(() => {
    const interval = setInterval(() => {
      if (document.visibilityState === 'visible' && !busyPlan) {
        fetchPlans();
      }
    }, AI_PROPOSALS_POLL_MS);
    const onFocus = () => {
      if (!busyPlan) {
        fetchPlans();
      }
    };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onFocus);
    return () => {
      clearInterval(interval);
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onFocus);
    };
  }, [fetchPlans, busyPlan]);

  const handleDecide = (planId, decision) => {
    if (decision === 'approve') {
      setApproveTarget(planId);
    } else {
      setRejectTarget(planId);
      setRejectReason('');
    }
  };

  const confirmApprove = async () => {
    if (!approveTarget) return;
    const planId = approveTarget;
    try {
      setBusyPlan(planId);
      await api.aiProposals.approve(planId, null);
      setToastKey((k) => k + 1);
      setToast({ type: 'success', message: 'Proposal approved.' });
      setApproveTarget(null);
      fetchPlans();
    } catch (err) {
      console.error('Failed to approve plan:', err);
      setToast({ type: 'error', message: apiHelpers.formatError(err) });
    } finally {
      setBusyPlan(null);
    }
  };

  const confirmReject = async () => {
    if (!rejectTarget) return;
    const planId = rejectTarget;
    try {
      setBusyPlan(planId);
      await api.aiProposals.reject(planId, rejectReason || null);
      setToastKey((k) => k + 1);
      setToast({ type: 'success', message: 'Proposal rejected.' });
      setRejectTarget(null);
      setRejectReason('');
      fetchPlans();
    } catch (err) {
      console.error('Failed to reject plan:', err);
      setToast({ type: 'error', message: apiHelpers.formatError(err) });
    } finally {
      setBusyPlan(null);
    }
  };

  const handleApproveStep = (planId, step) => {
    setStepApproveTarget({ planId, step });
  };

  const confirmApproveStep = async () => {
    if (!stepApproveTarget) return;
    const { planId, step } = stepApproveTarget;
    try {
      setBusyPlan(planId);
      await api.aiProposals.approveStep(planId, step.step_id);
      setToastKey((k) => k + 1);
      setToast({ type: 'success', message: `Step ${step.seq + 1} approved.` });
      setStepApproveTarget(null);
      fetchPlans();
    } catch (err) {
      console.error('Failed to approve step:', err);
      setToast({ type: 'error', message: apiHelpers.formatError(err) });
    } finally {
      setBusyPlan(null);
    }
  };

  const handleExecute = (planId) => {
    setExecuteTarget(planId);
  };

  const confirmExecute = async () => {
    if (!executeTarget) return;
    const planId = executeTarget;
    try {
      setBusyPlan(planId);
      const result = await api.aiProposals.execute(planId);
      if (result.status === 'blocked') {
        const reasons = (result.policy?.reasons || []).join(' ');
        setToastKey((k) => k + 1);
        setToast({ type: 'error', message: `Execution blocked by policy. ${reasons}`.trim() });
        setExecuteTarget(null);
      } else {
        setToast({ type: 'success', message: 'Execution started; tracking progress...' });
        setExecuteTarget(null);
        setExecutingPlanId(planId);
      }
      fetchPlans();
    } catch (err) {
      console.error('Failed to execute plan:', err);
      setToast({ type: 'error', message: apiHelpers.formatError(err) });
      setExecuteTarget(null);
    } finally {
      setBusyPlan(null);
    }
  };

  // Stream plan status changes via SSE for instant updates (replaces polling).
  useProposalStream({
    fetchPlans,
    busyPlan,
    executingPlanId,
    statusFilterRef,
    fetchRequestIdRef,
    initialLoadRef,
    setLoading,
    setPlans,
    setExecutingPlanId,
  });

  const handleExecuteAndWait = (planId) => {
    setExecuteAndWaitTarget(planId);
  };

  const confirmExecuteAndWait = async () => {
    if (!executeAndWaitTarget) return;
    const planId = executeAndWaitTarget;
    try {
      setBusyPlan(planId);
      const result = await api.aiProposals.executeAndWait(planId, 60);
      if (result.completed) {
        const status = result.plan?.status;
        setToastKey((k) => k + 1);
        setToast({
          type: status === 'succeeded' ? 'success' : 'error',
          message: `Delegated task ${status || 'finished'} in ${result.elapsed_seconds}s.`,
        });
      } else {
        setToastKey((k) => k + 1);
        setToast({
          type: 'error',
          message: `Timed out after ${result.elapsed_seconds}s; plan still ${result.plan?.status}.`,
        });
      }
      setExecuteAndWaitTarget(null);
      fetchPlans();
    } catch (err) {
      console.error('Failed to execute-and-wait:', err);
      setToast({ type: 'error', message: apiHelpers.formatError(err) });
    } finally {
      setBusyPlan(null);
    }
  };

  return (
    <div className="h-full flex flex-col overflow-hidden bg-[#0b0e13] p-2">
      {toast && (
        <Toast
          key={toastKey}
          title={toast.type === 'error' ? 'Error' : 'Done'}
          message={toast.message}
          type={toast.type}
          onClose={() => setToast(null)}
        />
      )}

      <ProposalConfirmDialogs
        approveTarget={approveTarget}
        rejectTarget={rejectTarget}
        rejectReason={rejectReason}
        executeTarget={executeTarget}
        executeAndWaitTarget={executeAndWaitTarget}
        stepApproveTarget={stepApproveTarget}
        busyPlan={busyPlan}
        onCloseApprove={() => setApproveTarget(null)}
        onConfirmApprove={confirmApprove}
        onCloseReject={() => setRejectTarget(null)}
        onConfirmReject={confirmReject}
        onRejectReasonChange={setRejectReason}
        onCloseExecute={() => setExecuteTarget(null)}
        onConfirmExecute={confirmExecute}
        onCloseExecuteAndWait={() => setExecuteAndWaitTarget(null)}
        onConfirmExecuteAndWait={confirmExecuteAndWait}
        onCloseStepApprove={() => setStepApproveTarget(null)}
        onConfirmApproveStep={confirmApproveStep}
      />

      <div className="container mx-auto max-w-7xl h-full flex flex-col">
        <div className="shrink-0 mb-4 space-y-4">
          <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
            <div>
              <h1 className="text-3xl font-bold tracking-tight mb-1 text-white flex items-center gap-2">
                <Sparkles className="h-7 w-7 text-indigo-400" />
                AI Action Proposals
              </h1>
              <p className="text-gray-400 text-sm">
                Review AI-proposed device actions. Approving records a decision — nothing is
                executed automatically.
              </p>
            </div>
            <span className="text-xs text-gray-500">
              Live updates via SSE (fallback refresh 60s)
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-gray-500">{plans.length} plan(s)</span>
            {statusFilter === 'pending_approval' && (
              <span className="text-sm text-yellow-400">
                {pendingApprovalCount(plans)} awaiting your review
              </span>
            )}
          </div>
        </div>

        {/* Phase E: reliability + cross-session task aggregation overview */}
        <div className="shrink-0 mb-4 max-h-[50vh] overflow-y-auto pr-1">
          <AIReliabilityPanel statusFilter={statusFilter} onStatusFilterChange={setStatusFilter} />
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto">
          {loading ? (
            <div className="flex justify-center items-center h-64">
              <Loader2 className="h-8 w-8 animate-spin text-primary" />
            </div>
          ) : plans.length === 0 ? (
            <Card className="p-8 text-center text-gray-400 border-dashed border-border bg-card">
              <Sparkles className="h-8 w-8 mx-auto mb-3 opacity-50" />
              <p className="mb-1">No AI action proposals to review</p>
              <p className="text-sm text-gray-500">
                Proposals appear here once the AI suggests a device action and the trust gate makes
                it actionable.
              </p>
            </Card>
          ) : (
            <div className="space-y-3">
              {plans.map((plan) => (
                <PlanCard
                  key={plan.plan_id}
                  plan={plan}
                  busy={busyPlan === plan.plan_id}
                  isExecuting={executingPlanId === plan.plan_id}
                  highlighted={plan.plan_id === highlightPlanId}
                  highlightRef={highlightedRef}
                  onApprove={() => handleDecide(plan.plan_id, 'approve')}
                  onReject={() => handleDecide(plan.plan_id, 'reject')}
                  onExecute={() => handleExecute(plan.plan_id)}
                  onExecuteAndWait={() => handleExecuteAndWait(plan.plan_id)}
                  onApproveStep={(step) => handleApproveStep(plan.plan_id, step)}
                />
              ))}
              {hasMore && (
                <div className="flex justify-center pt-2 pb-4">
                  <Button
                    variant="ghost"
                    onClick={loadMorePlans}
                    disabled={loadingMore}
                    className="text-gray-300 hover:text-white hover:bg-gray-700/40"
                  >
                    {loadingMore ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
                    {loadingMore ? 'Loading...' : 'Load more'}
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function pendingApprovalCount(plans) {
  return plans.filter((plan) => plan.status === 'pending_approval').length;
}

function planTargets(plan) {
  return [...new Set((plan.steps || []).map((step) => step.target_device_id))].filter(Boolean);
}

function executionBarClass(status) {
  if (status === 'succeeded') return 'bg-green-500';
  if (status === 'failed' || status === 'rolled_back') return 'bg-red-500';
  return 'bg-blue-500 animate-pulse';
}

function executionWidth(plan) {
  if (['succeeded', 'failed', 'rolled_back'].includes(plan.status)) return '100%';
  if (plan.steps && plan.steps.length > 0) {
    const done = plan.steps.filter((step) => step.status === 'done').length;
    return `${Math.round((done / plan.steps.length) * 100)}%`;
  }
  return '10%';
}

function PlanStepsList({ planId, steps = [], busy, onApproveStep }) {
  return (
    <div className="space-y-1.5">
      {steps.map((step) => (
        <div
          key={`${planId}-${step.seq}`}
          className="flex flex-wrap items-center gap-2 text-xs text-gray-400"
        >
          <Cpu className="h-3.5 w-3.5 text-indigo-400 shrink-0" />
          <span className="font-mono text-gray-200">{step.action}</span>
          <span className="text-gray-500">→</span>
          <span className="font-mono text-gray-300 truncate">{step.target_device_id}</span>
          {step.status !== 'pending' && <AIStatusBadge status={step.status} />}
          {step.status === 'awaiting_approval' && (
            <Button
              size="sm"
              onClick={() => onApproveStep(step)}
              disabled={busy}
              className="h-6 px-2 text-xs bg-teal-600 text-white hover:bg-teal-700"
            >
              <CheckCircle className="h-3 w-3 mr-1" />
              Approve step
            </Button>
          )}
        </div>
      ))}
    </div>
  );
}

function PlanExecutionProgress({ plan }) {
  return (
    <div className="mt-2">
      <div className="flex items-center gap-2 text-xs text-gray-400 mb-1">
        <Loader2 className="h-3 w-3 animate-spin text-blue-400" />
        <span>Executing... {plan.status}</span>
      </div>
      <div className="h-1.5 w-full rounded-full bg-gray-800 overflow-hidden">
        <div
          className={`h-full rounded-full transition-all duration-500 ${executionBarClass(plan.status)}`}
          style={{ width: executionWidth(plan) }}
        />
      </div>
    </div>
  );
}

function PlanDryRunResult({ result }) {
  return (
    <div className="mt-2 rounded-md border border-border bg-[#0b0e13] p-3 text-xs space-y-1">
      <div className="flex items-center gap-2">
        <span className="text-gray-400">Dry run:</span>
        <span className={result.policy?.allowed ? 'text-green-400' : 'text-red-400'}>
          {result.policy?.allowed ? 'policy OK' : 'policy blocked'}
        </span>
      </div>
      {(result.steps || []).map((step, idx) => (
        <div key={idx} className="space-y-0.5 text-gray-300">
          <div className="flex flex-wrap gap-2">
            <span className="font-mono">{step.action}</span>
            <span className="text-gray-500">→</span>
            <span className="font-mono text-gray-400">{step.target_device_id}</span>
            <span className={step.policy_allowed ? 'text-green-400' : 'text-red-400'}>
              {step.policy_allowed ? 'allowed' : 'blocked'}
            </span>
            {step.predicted_change && (
              <span className="text-gray-500">{JSON.stringify(step.predicted_change)}</span>
            )}
          </div>
          {step.command_preview && (
            <div className="font-mono text-[11px] text-teal-300/80 break-all whitespace-pre-wrap">
              Generated command: {step.command_preview}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function PlanMeta({ plan, targets }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-500">
      <span className="font-mono">{plan.plan_id}</span>
      {targets.length > 0 && <span>devices: {targets.join(', ')}</span>}
      {typeof plan.trust?.score === 'number' && (
        <span>
          trust {Math.round(plan.trust.score * 100)}% ({plan.trust.mode})
        </span>
      )}
    </div>
  );
}

function PlanActions({
  plan,
  busy,
  dryRunning,
  onApprove,
  onReject,
  onExecute,
  onExecuteAndWait,
  onDryRun,
}) {
  const reviewable = plan.status === 'pending_approval';
  const executable = plan.status === 'approved';
  return (
    <div className="flex md:flex-col gap-2 shrink-0">
      {reviewable && (
        <>
          <Button
            size="sm"
            onClick={onApprove}
            disabled={busy}
            className="bg-teal-600 text-white hover:bg-teal-700"
          >
            <CheckCircle className="h-4 w-4 mr-1" />
            Approve
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={onReject}
            disabled={busy}
            className="text-red-400 hover:text-red-300 hover:bg-red-500/10"
          >
            <XCircle className="h-4 w-4 mr-1" />
            Reject
          </Button>
        </>
      )}
      {executable && (
        <>
          <Button
            size="sm"
            onClick={onExecute}
            disabled={busy}
            className="bg-indigo-600 text-white hover:bg-indigo-700"
          >
            <PlayCircle className="h-4 w-4 mr-1" />
            Execute
          </Button>
          <Button
            size="sm"
            onClick={onExecuteAndWait}
            disabled={busy}
            className="bg-emerald-600 text-white hover:bg-emerald-700"
          >
            <PlayCircle className="h-4 w-4 mr-1" />
            Execute &amp; wait
          </Button>
        </>
      )}
      <Button
        variant="ghost"
        size="sm"
        onClick={onDryRun}
        disabled={busy || dryRunning}
        className="text-gray-300 hover:text-white hover:bg-gray-700/40"
      >
        {dryRunning ? (
          <Loader2 className="h-4 w-4 mr-1 animate-spin" />
        ) : (
          <Activity className="h-4 w-4 mr-1" />
        )}
        Dry run
      </Button>
    </div>
  );
}

function PlanCard({
  plan,
  busy,
  isExecuting,
  highlighted,
  highlightRef,
  onApprove,
  onReject,
  onExecute,
  onExecuteAndWait,
  onApproveStep,
}) {
  const [dryRunResult, setDryRunResult] = useState(null);
  const [dryRunning, setDryRunning] = useState(false);
  const targets = planTargets(plan);

  const handleDryRun = async () => {
    setDryRunning(true);
    try {
      const result = await api.aiProposals.dryRun(plan.plan_id);
      setDryRunResult(result);
    } catch (err) {
      console.error('Dry run failed:', err);
    } finally {
      setDryRunning(false);
    }
  };

  return (
    <Card
      ref={highlighted ? highlightRef : null}
      className={`p-4 bg-card border-border ${
        highlighted ? 'ring-2 ring-indigo-500 border-indigo-500/40' : ''
      }`}
    >
      <div className="flex flex-col md:flex-row md:items-start justify-between gap-4">
        <div className="flex-1 min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <AIStatusBadge status={plan.status} />
            <span className="inline-flex items-center gap-1 text-xs text-gray-400">
              <ShieldAlert className="h-3.5 w-3.5" />
              {plan.risk_tier}
            </span>
            {plan.reversible && <span className="text-xs text-gray-500">reversible</span>}
            <span className="inline-flex items-center gap-1 text-xs text-gray-500">
              <Clock className="h-3.5 w-3.5" />
              {plan.created_at ? new Date(plan.created_at).toLocaleString() : '-'}
            </span>
          </div>

          <p className="text-sm text-gray-200">{plan.rationale || 'No rationale provided.'}</p>

          <PlanStepsList
            planId={plan.plan_id}
            steps={plan.steps}
            busy={busy}
            onApproveStep={onApproveStep}
          />

          {isExecuting && <PlanExecutionProgress plan={plan} />}
          {dryRunResult && <PlanDryRunResult result={dryRunResult} />}
          {plan.outcome && <OutcomeLine outcome={plan.outcome} />}
          <PlanMeta plan={plan} targets={targets} />
        </div>

        <PlanActions
          plan={plan}
          busy={busy}
          dryRunning={dryRunning}
          onApprove={onApprove}
          onReject={onReject}
          onExecute={onExecute}
          onExecuteAndWait={onExecuteAndWait}
          onDryRun={handleDryRun}
        />
      </div>
    </Card>
  );
}

function OutcomeLine({ outcome }) {
  if (outcome.rolled_back) {
    return (
      <p className="text-xs text-purple-400">
        Rolled back{outcome.rollback_success === false ? ' (rollback failed)' : ' successfully'}.
      </p>
    );
  }
  if (outcome.verified) {
    return <p className="text-xs text-green-400">Verified against the device.</p>;
  }
  if (outcome.error) {
    return <p className="text-xs text-red-400">Failed: {outcome.error}</p>;
  }
  return null;
}
