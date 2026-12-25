import React, { useState, useEffect, useCallback, useRef } from 'react';
import { Link } from 'react-router-dom';
import { Loader2, RefreshCw, Sparkles, Activity, ListChecks } from 'lucide-react';
import api, { apiHelpers } from '@/services/api';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import AIStatusBadge from './AIStatusBadge';

const STATUS_ORDER = [
  'pending_approval',
  'approved',
  'executing',
  'succeeded',
  'failed',
  'rolled_back',
  'rejected',
  'blocked',
  'expired',
  'proposed',
];

function pct(value) {
  if (typeof value !== 'number' || Number.isNaN(value)) {
    return '0%';
  }
  return `${Math.round(value * 100)}%`;
}

function applySummaryResult(result, setSummary) {
  if (result.status === 'fulfilled') {
    setSummary(result.value);
    return null;
  }
  return apiHelpers.formatError(result.reason);
}

function applyReliabilityResult(result, setReliability) {
  if (result.status === 'fulfilled') {
    if (result.value?.status === 'error') {
      return result.value?.message || 'Reliability metrics unavailable.';
    }
    setReliability(result.value);
    return null;
  }
  return apiHelpers.formatError(result.reason);
}

function applyAutonomyResult(result, setAutonomy) {
  if (result.status === 'fulfilled') {
    setAutonomy(result.value);
    return null;
  }
  return apiHelpers.formatError(result.reason);
}

async function fetchCalibrationResult(selectedOs) {
  if (typeof api.ai.getCalibration !== 'function') return { skipped: true };
  try {
    return { data: await api.ai.getCalibration(30, selectedOs || null) };
  } catch (err) {
    return { error: apiHelpers.formatError(err) };
  }
}

async function fetchPanelBundle(selectedOs, effectiveStatus) {
  const [summaryData, reliabilityData, autonomyData] = await Promise.allSettled([
    api.ai.getPlanSummary(30, null, selectedOs || null, effectiveStatus || null),
    api.ai.getReliability(30, null, selectedOs || null),
    api.ai.getAutonomy(selectedOs || null),
  ]);
  const calibrationResult = await fetchCalibrationResult(selectedOs);
  return { summaryData, reliabilityData, autonomyData, calibrationResult };
}

function applyPanelBundle(bundle, setters) {
  const nextErrors = {};
  const summaryError = applySummaryResult(bundle.summaryData, setters.setSummary);
  if (summaryError) nextErrors.summary = summaryError;
  const reliabilityError = applyReliabilityResult(bundle.reliabilityData, setters.setReliability);
  if (reliabilityError) nextErrors.reliability = reliabilityError;
  const autonomyError = applyAutonomyResult(bundle.autonomyData, setters.setAutonomy);
  if (autonomyError) nextErrors.autonomy = autonomyError;

  if (bundle.calibrationResult.data && bundle.calibrationResult.data.status !== 'error') {
    setters.setCalibration(bundle.calibrationResult.data);
  } else if (bundle.calibrationResult.error) {
    nextErrors.calibration = bundle.calibrationResult.error;
  }
  return nextErrors;
}

function planTimestamp(plan) {
  const at = plan.settled_at || plan.updated_at || plan.created_at;
  return at ? new Date(at).toLocaleString() : '-';
}

function autonomyTargets(level) {
  const lvl = level?.level ?? 0;
  if (lvl >= 3) {
    return {
      lvl,
      nextLabel: 'L3 (max level reached)',
      sampleTarget: 0,
      successTarget: 0,
      needsRollback: false,
    };
  }
  if (lvl === 2) {
    return {
      lvl,
      nextLabel: 'L2 → L3',
      sampleTarget: 200,
      successTarget: 0.995,
      needsRollback: true,
    };
  }
  if (lvl === 1) {
    return {
      lvl,
      nextLabel: 'L1 → L2',
      sampleTarget: 50,
      successTarget: 0.98,
      needsRollback: false,
    };
  }
  return { lvl, nextLabel: 'L0 → L1', sampleTarget: 1, successTarget: 0, needsRollback: false };
}

function ErrorSummary({ errors }) {
  if (Object.keys(errors).length === 0) return null;
  return (
    <div className="mt-3 text-sm text-yellow-400">
      <p>Some AI metrics could not be loaded:</p>
      <ul className="list-disc list-inside">
        {Object.entries(errors).map(([section, message]) => (
          <li key={section}>
            {section}: {message}
          </li>
        ))}
      </ul>
    </div>
  );
}

function SummarySection({
  summary,
  statusEntries,
  statusFilter,
  onStatusFilterChange,
  onSelectStatus,
}) {
  if (!summary) return null;
  return (
    <>
      <div className="mt-4 grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-lg border border-border bg-[#0b0e13] p-3">
          <p className="text-xs text-gray-500 uppercase tracking-wide">Delegated tasks</p>
          <p className="text-2xl font-bold text-white mt-1">{summary.total ?? 0}</p>
          <p className="text-xs text-gray-500 mt-1">last {summary.period_days ?? 30} days</p>
        </div>
        <div className="rounded-lg border border-border bg-[#0b0e13] p-3 md:col-span-2">
          <p className="text-xs text-gray-500 uppercase tracking-wide mb-2">Tasks by status</p>
          <div className="flex flex-wrap gap-2">
            {statusEntries.length === 0 && (
              <span className="text-sm text-gray-500">No delegated tasks in this window.</span>
            )}
            {statusEntries.map(([status, count]) => (
              <button
                key={status}
                type="button"
                onClick={() => {
                  const nextStatus = statusFilter === status ? '' : status;
                  if (onStatusFilterChange) onStatusFilterChange(nextStatus);
                  onSelectStatus(nextStatus);
                }}
                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium border transition-colors ${
                  statusFilter === status
                    ? 'bg-indigo-600 text-white border-indigo-500'
                    : 'bg-gray-800 text-gray-300 border-gray-700 hover:bg-gray-700/60 hover:text-white'
                }`}
              >
                <AIStatusBadge status={status} />
                <span className="font-mono text-white">{count}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
      <RecentPlansSection plans={summary.recent || []} statusFilter={statusFilter} />
    </>
  );
}

function RecentPlanRow({ plan }) {
  const targetDevice = plan.target_device_id;
  const row = (
    <div className="flex flex-wrap items-center gap-2 text-sm rounded-md border border-border bg-[#0b0e13] px-3 py-2 hover:border-indigo-500/40 transition-colors">
      <AIStatusBadge status={plan.status} />
      <span className="font-mono text-xs text-gray-300">{plan.plan_id}</span>
      <span className="text-xs text-gray-500">{plan.step_count} step(s)</span>
      <span className="text-xs text-gray-400">by {plan.created_by || 'unknown'}</span>
      <span className="text-xs text-gray-500">{planTimestamp(plan)}</span>
      {targetDevice && <span className="text-xs text-indigo-300">→ push history</span>}
    </div>
  );
  if (!targetDevice) return row;
  return (
    <Link to={`/device/${targetDevice}/history`} className="block">
      {row}
    </Link>
  );
}

function RecentPlansSection({ plans, statusFilter }) {
  if (plans.length === 0) return null;
  return (
    <div className="mt-4">
      <p className="text-xs text-gray-500 uppercase tracking-wide mb-2 flex items-center gap-1">
        <ListChecks className="h-3.5 w-3.5" />
        Recent delegated tasks
        {statusFilter && (
          <span className="text-indigo-300 font-normal normal-case">— {statusFilter}</span>
        )}
      </p>
      <div className="space-y-2 max-h-[240px] overflow-y-auto pr-1">
        {plans.map((plan) => (
          <RecentPlanRow key={plan.plan_id} plan={plan} />
        ))}
      </div>
    </div>
  );
}

function ReliabilitySection({ reliability }) {
  if (!reliability) return null;
  const actionEntries = Object.entries(reliability.action_types || {});
  return (
    <div className="mt-4">
      <p className="text-xs text-gray-500 uppercase tracking-wide mb-2 flex items-center gap-1">
        <Sparkles className="h-3.5 w-3.5" />
        Reliability by action type
      </p>
      {actionEntries.length === 0 ? (
        <p className="text-sm text-gray-500">No action outcomes recorded yet.</p>
      ) : (
        <div className="space-y-2 max-h-[180px] min-h-0 overflow-y-auto pr-1">
          {actionEntries.map(([action, entry]) => (
            <div key={action} className="rounded-md border border-border bg-[#0b0e13] px-3 py-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-sm text-gray-100">{action}</span>
                <span className="text-xs text-gray-500">
                  {entry.counts?.proposed ?? 0} proposed · {pct(entry.rates?.proposal_acceptance)}{' '}
                  accepted
                </span>
              </div>
              <div className="mt-2 grid grid-cols-2 md:grid-cols-4 gap-2 text-xs">
                <div>
                  <span className="text-gray-500">execution success </span>
                  <span className="text-gray-200">{pct(entry.rates?.execution_success)}</span>
                </div>
                <div>
                  <span className="text-gray-500">verified improvement </span>
                  <span className="text-gray-200">{pct(entry.rates?.verified_improvement)}</span>
                </div>
                <div>
                  <span className="text-gray-500">rollback rate </span>
                  <span className="text-gray-200">{pct(entry.rates?.rollback_rate)}</span>
                </div>
                <div>
                  <span className="text-gray-500">failed </span>
                  <span className="text-gray-200">{entry.counts?.failed ?? 0}</span>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function CalibrationSection({ calibration }) {
  if (!calibration?.bands) return null;
  const byOsEntries = Object.entries(calibration.by_os || {});
  return (
    <div className="mt-4">
      <div className="flex items-center justify-between mb-2">
        <p className="text-xs text-gray-500 uppercase tracking-wide">
          Confidence calibration (trust vs. observed success)
        </p>
      </div>
      <div className="space-y-1 text-xs text-gray-300">
        {Object.entries(calibration.bands).map(([band, entry]) => (
          <div key={band} className="flex flex-wrap items-center gap-2">
            <span className="font-mono w-36 whitespace-nowrap">{entry.label || band}</span>
            <span>{entry.plans} plan(s)</span>
            <span>trust {pct(entry.avg_trust_score)}</span>
            <span>observed {pct(entry.observed_success_rate)}</span>
            <span>gap {pct(entry.calibration_gap)}</span>
          </div>
        ))}
      </div>
      {byOsEntries.length > 1 && (
        <div className="mt-3 space-y-2">
          <p className="text-xs text-gray-500 uppercase tracking-wide">Per-OS breakdown</p>
          {byOsEntries.map(([osf, osBands]) => (
            <div key={osf} className="text-xs text-gray-400">
              <span className="font-mono text-gray-300">
                {osf === 'unknown' ? 'Unknown OS' : osf}
              </span>
              {Object.entries(osBands).map(([band, entry]) =>
                entry.plans > 0 ? (
                  <span key={band} className="ml-2">
                    {entry.label || band}: {entry.plans} plan(s), gap {pct(entry.calibration_gap)}
                  </span>
                ) : null
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function AutonomyLevelCard({ action, level }) {
  const { lvl, nextLabel, sampleTarget, successTarget, needsRollback } = autonomyTargets(level);
  const samples = level?.sample_count ?? 0;
  const success = level?.success_rate ?? 0;
  const rollback = level?.rollback_proven ?? false;
  const samplePct =
    sampleTarget > 0 ? Math.min(100, Math.round((samples / sampleTarget) * 100)) : 100;
  const successGap = Math.max(0, successTarget - success);
  const sampleGap = Math.max(0, sampleTarget - samples);
  return (
    <div className="rounded-md border border-border bg-[#0b0e13] px-3 py-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-mono text-sm text-gray-100">{action}</span>
        <span className="text-xs text-indigo-300 font-medium">{nextLabel}</span>
      </div>
      {lvl < 3 && (
        <div className="mt-2 space-y-1.5 text-xs">
          <div>
            <div className="flex justify-between text-gray-400 mb-0.5">
              <span>Samples</span>
              <span>
                {samples} / {sampleTarget}
                {sampleGap > 0 && (
                  <span className="text-amber-400 ml-1">(need {sampleGap} more)</span>
                )}
              </span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-gray-800 overflow-hidden">
              <div
                className="h-full bg-indigo-500 transition-all"
                style={{ width: `${samplePct}%` }}
              />
            </div>
          </div>
          {sampleTarget > 1 && (
            <div className="flex items-center gap-2 text-gray-400">
              <span>Success rate</span>
              <span className="text-gray-200">{pct(success)}</span>
              <span className="text-gray-500">/</span>
              <span>{pct(successTarget)}</span>
              {successGap > 0 && <span className="text-amber-400">(gap {pct(successGap)})</span>}
            </div>
          )}
          {needsRollback && (
            <div className="flex items-center gap-2 text-gray-400">
              <span>Rollback proven</span>
              <span className={rollback ? 'text-green-400' : 'text-amber-400'}>
                {rollback ? 'Yes' : 'No (required for L3)'}
              </span>
            </div>
          )}
        </div>
      )}
      {lvl >= 3 && (
        <p className="text-xs text-green-400 mt-1">Auto-execute enabled (no approval needed)</p>
      )}
    </div>
  );
}

function PerOsAutonomy({ autonomy }) {
  const rows = Object.entries(autonomy).filter(
    ([, level]) => level?.by_os && Object.keys(level.by_os).length > 0
  );
  if (rows.length === 0) return null;
  return (
    <div className="mt-2 space-y-1">
      <p className="text-xs text-gray-500 uppercase tracking-wide">Per-OS autonomy</p>
      {rows.map(([action, level]) => (
        <div key={action} className="text-xs text-gray-400">
          <span className="font-mono text-gray-300">{action}</span>
          {Object.entries(level.by_os).map(([osf, osLevel]) => (
            <span key={osf} className="ml-2">
              {osf}: L{osLevel.level} ({osLevel.sample_count} runs)
            </span>
          ))}
        </div>
      ))}
    </div>
  );
}

function AutonomySection({ autonomy, selectedOs }) {
  if (!autonomy || Object.keys(autonomy).length === 0) return null;
  return (
    <div className="mt-4">
      <p className="text-xs text-gray-500 uppercase tracking-wide mb-2">
        Autonomy levels (progress to next milestone)
      </p>
      <div className="space-y-3">
        {Object.entries(autonomy).map(([action, level]) => (
          <AutonomyLevelCard key={action} action={action} level={level} />
        ))}
      </div>
      {selectedOs === '' && <PerOsAutonomy autonomy={autonomy} />}
    </div>
  );
}

export default function AIReliabilityPanel({ statusFilter, onStatusFilterChange }) {
  const [summary, setSummary] = useState(null);
  const [reliability, setReliability] = useState(null);
  const [autonomy, setAutonomy] = useState(null);
  const [calibration, setCalibration] = useState(null);
  const [selectedOs, setSelectedOs] = useState('');
  const [loading, setLoading] = useState(true);
  const [errors, setErrors] = useState({});
  const fetchRequestIdRef = useRef(0);
  const initialLoadRef = useRef(true);

  const fetchAll = useCallback(
    async (statusOverride) => {
      const requestId = ++fetchRequestIdRef.current;
      const effectiveStatus = statusOverride !== undefined ? statusOverride : statusFilter;
      try {
        if (initialLoadRef.current) setLoading(true);
        const bundle = await fetchPanelBundle(selectedOs, effectiveStatus);
        // A newer refresh (SSE burst or badge click) supersedes this one.
        if (requestId !== fetchRequestIdRef.current) return;
        setErrors(
          applyPanelBundle(bundle, {
            setSummary,
            setReliability,
            setAutonomy,
            setCalibration,
          })
        );
      } finally {
        if (requestId === fetchRequestIdRef.current) {
          setLoading(false);
          initialLoadRef.current = false;
        }
      }
    },
    [selectedOs, statusFilter]
  );

  useEffect(() => {
    fetchAll();
    const onPlanUpdated = () => fetchAll();
    window.addEventListener('ai:plan-updated', onPlanUpdated);
    return () => window.removeEventListener('ai:plan-updated', onPlanUpdated);
  }, [fetchAll]);

  const byStatus = summary?.by_status || {};
  const statusEntries = Object.entries(byStatus)
    .filter(([status]) => STATUS_ORDER.includes(status))
    .sort((a, b) => STATUS_ORDER.indexOf(a[0]) - STATUS_ORDER.indexOf(b[0]));

  if (loading) {
    return (
      <Card className="p-6 bg-card border-border">
        <div className="flex justify-center items-center h-32">
          <Loader2 className="h-8 w-8 animate-spin text-primary" />
        </div>
      </Card>
    );
  }

  return (
    <Card className="p-4 bg-card border-border overflow-hidden">
      <div className="flex items-start justify-between gap-4">
        <div className="flex-1 min-w-0">
          <h2 className="text-lg font-semibold text-white flex items-center gap-2">
            <Activity className="h-5 w-5 text-indigo-400" />
            AI Reliability &amp; Task Delegation
          </h2>
          <p className="text-sm text-gray-400 mt-1">
            Aggregated AI action outcomes for paired devices over the last 30 days, plus the current
            autonomy posture.
          </p>
        </div>
        <div className="flex items-center gap-3 shrink-0">
          <div className="flex items-center gap-2">
            <label className="text-xs text-gray-500">OS:</label>
            <select
              value={selectedOs}
              onChange={(e) => setSelectedOs(e.target.value)}
              className="text-xs bg-gray-800 border border-gray-700 rounded px-2 py-1 text-gray-300"
            >
              <option value="">All OS</option>
              <option value="windows">Windows</option>
              <option value="linux">Linux</option>
              <option value="macos">macOS</option>
              <option value="android">Android</option>
              <option value="ios">iOS</option>
            </select>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => fetchAll()}
            disabled={loading}
            className="text-gray-400 hover:text-white"
          >
            <RefreshCw className={`h-4 w-4 mr-2 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
        </div>
      </div>

      <ErrorSummary errors={errors} />
      <SummarySection
        summary={summary}
        statusEntries={statusEntries}
        statusFilter={statusFilter}
        onStatusFilterChange={onStatusFilterChange}
        onSelectStatus={fetchAll}
      />
      <ReliabilitySection reliability={reliability} />
      <CalibrationSection calibration={calibration} />
      <AutonomySection autonomy={autonomy} selectedOs={selectedOs} />
    </Card>
  );
}
