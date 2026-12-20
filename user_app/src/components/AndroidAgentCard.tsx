import { useEffect } from 'react'
import { useAndroidAgent } from '../hooks/useAndroidAgent'
import type { AndroidAgentStatus } from '../services/homepotAgentPlugin'

const STATE_LABELS: Record<string, string> = {
  stopped: 'Stopped',
  starting: 'Starting',
  running: 'Running',
  reconnecting: 'Reconnecting',
  error: 'Error',
}

function stateLabel(state: string | undefined): string {
  if (!state) return 'Unknown'
  return STATE_LABELS[state] ?? state
}

function formatHeartbeat(iso: string | null): string {
  if (!iso) return 'No heartbeat yet'
  try {
    return new Date(iso).toLocaleTimeString('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
  } catch {
    return iso
  }
}

function backendLabel(status: {
  state: string
  running: boolean
  lastHeartbeat: string | null
  lastBackendError: string | null
}): string {
  if (status.lastBackendError) return `Unreachable: ${status.lastBackendError}`
  if (status.state === 'running' && status.lastHeartbeat) return 'Reachable'
  if (status.state === 'running') return 'Waiting for first heartbeat'
  if (status.running) return 'Connecting'
  return 'Inactive'
}

export default function AndroidAgentCard({
  showControls = false,
  onStatusChange,
}: {
  showControls?: boolean
  onStatusChange?: (status: AndroidAgentStatus | null) => void
}) {
  const {
    available,
    status,
    loading,
    busy,
    error,
    refresh,
    start,
    stop,
    openBatterySettings,
  } = useAndroidAgent()

  useEffect(() => {
    onStatusChange?.(status)
  }, [status, onStatusChange])

  if (!available) return null

  return (
    <div className="px-5 pt-4">
      <div className="flex items-center justify-between mb-2">
        <p className="text-slate-500 text-xs font-medium uppercase tracking-widest">Agent Runtime</p>
        {showControls && (
          <button
            type="button"
            onClick={() => void refresh()}
            disabled={busy}
            className="text-[11px] text-slate-400 hover:text-slate-200 disabled:opacity-50"
          >
            Refresh
          </button>
        )}
      </div>
      <div className="bg-slate-700 rounded-xl border border-slate-600 p-3 space-y-2 text-xs">
        {!status && loading && (
          <p className="text-slate-400">Checking embedded agent state...</p>
        )}
        {!status && !loading && !error && (
          <p className="text-slate-400">Agent status is unavailable.</p>
        )}
        {status && (
          <>
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-400">State</span>
              <span className="text-slate-100 font-medium">
                {stateLabel(status.state)}
              </span>
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-400">Last heartbeat</span>
              <span className="text-slate-200 font-mono">
                {formatHeartbeat(status.lastHeartbeat)}
              </span>
            </div>
            <div className="flex items-start justify-between gap-2">
              <span className="text-slate-400 shrink-0">Backend</span>
              <span
                className={
                  status.lastBackendError
                    ? 'text-amber-300 text-right break-words'
                    : 'text-slate-200 text-right'
                }
              >
                {backendLabel(status)}
              </span>
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-400">Push</span>
              <span className="text-slate-200 text-right">
                {status.pushAvailable
                  ? status.pushTokenPresent
                    ? 'FCM ready'
                    : 'FCM token pending'
                  : status.pollingFallback
                    ? 'Unavailable - polling fallback'
                    : 'Unavailable'}
              </span>
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-400">Restarts</span>
              <span className="text-slate-200 font-mono">{status.restartCount}</span>
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-400">Battery optimization</span>
              <span className={status.batteryOptimizationIgnored ? 'text-emerald-300' : 'text-amber-300'}>
                {status.batteryOptimizationIgnored ? 'Not restricted' : 'May pause background work'}
              </span>
            </div>
            {!status.batteryOptimizationIgnored && (
              <div className="rounded-lg border border-amber-900/60 bg-amber-950/40 p-2.5">
                <p className="text-amber-200 leading-snug">
                  Android may pause background work while battery optimization is active.
                  Allow unrestricted battery use for this app if the device must stay online.
                </p>
                <button
                  type="button"
                  onClick={() => void openBatterySettings()}
                  className="mt-2 w-full rounded-lg border border-amber-700 bg-amber-900/40 px-3 py-1.5 text-amber-200 hover:bg-amber-900/60 transition-colors"
                >
                  Open battery settings
                </button>
              </div>
            )}
            {showControls && (
              <div className="flex gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => void start().catch(() => {})}
                  disabled={busy || status.running}
                  className="flex-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-600 disabled:text-slate-400 px-3 py-1.5 font-medium text-white transition-colors"
                >
                  Start agent
                </button>
                <button
                  type="button"
                  onClick={() => void stop().catch(() => {})}
                  disabled={busy || !status.running}
                  className="flex-1 rounded-lg border border-slate-500 bg-slate-800 hover:bg-slate-700 disabled:opacity-50 px-3 py-1.5 font-medium text-slate-200 transition-colors"
                >
                  Stop agent
                </button>
              </div>
            )}
          </>
        )}
        {error && (
          <p role="alert" className="text-red-400 break-words">
            {error}
          </p>
        )}
      </div>
    </div>
  )
}
