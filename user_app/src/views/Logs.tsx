import { useState, useEffect, useCallback, useRef } from 'react'
import TabBar from '../components/TabBar'
import Icon from '../components/Icon'
import { credentialStorage } from '../services/credentialStorage'
import {
  fetchDeviceLogs,
  fetchDeviceAuditEvents,
  fetchDeviceCommandHistory,
  fetchDeviceAlerts,
  fetchDeviceJobHistory,
} from '../services/api'
import type {
  DeviceLog,
  AuditEvent,
  CommandHistoryEntry,
  AlertEvent,
  JobHistoryEntry,
} from '../services/api'
import { ApiError } from '../services/api'
import {
  getAndroidAgentStatus,
  getRecentAndroidLogs,
  isAndroidNativeAgentAvailable,
} from '../services/androidAgent'
import type { AndroidAgentStatus } from '../services/androidAgent'
import { APP_EVENTS_POLL_MS, DEVICE_LOG_LIMIT, LOGS_POLL_MS } from '../config/polling'

interface AppLogEntry {
  id: string
  timestamp: string
  level: string
  category: string
  message: string
}

// The device emits a status report roughly every 30s, so a larger window is
// just a wall of near-identical lines. The Logs page only surfaces the latest
// few entries.

function formatTime(iso: string | null): string {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString('en-GB', {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
  } catch {
    return '—'
  }
}

const SEVERITY_COLORS: Record<string, string> = {
  info: 'bg-sky-500',
  warning: 'bg-amber-500',
  error: 'bg-red-500',
  critical: 'bg-red-600',
}

function severityDot(severity: string): string {
  return SEVERITY_COLORS[severity.toLowerCase()] ?? 'bg-slate-500'
}

function formatEventType(eventType: string): string {
  return eventType.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

const COMMAND_STATUS_META: Record<string, { label: string; dot: string }> = {
  pending: { label: 'Queued', dot: 'bg-amber-400' },
  sent: { label: 'Acknowledged', dot: 'bg-blue-500' },
  completed: { label: 'Completed', dot: 'bg-emerald-500' },
  failed: { label: 'Failed', dot: 'bg-red-500' },
  expired: { label: 'Expired', dot: 'bg-slate-500' },
}

function commandStatusMeta(status: string): { label: string; dot: string } {
  const normalized = (status || '').toLowerCase()
  return (
    COMMAND_STATUS_META[normalized] ?? {
      label: status || 'Unknown',
      dot: 'bg-slate-400',
    }
  )
}

const JOB_STATUS_META: Record<string, { label: string; dot: string }> = {
  pending: { label: 'Queued', dot: 'bg-amber-400' },
  queued: { label: 'Queued', dot: 'bg-amber-400' },
  sent: { label: 'Acknowledged', dot: 'bg-blue-500' },
  acknowledged: { label: 'Acknowledged', dot: 'bg-blue-500' },
  completed: { label: 'Completed', dot: 'bg-emerald-500' },
  failed: { label: 'Failed', dot: 'bg-red-500' },
  cancelled: { label: 'Cancelled', dot: 'bg-slate-500' },
}

function jobStatusMeta(status: string): { label: string; dot: string } {
  const normalized = (status || '').toLowerCase()
  return (
    JOB_STATUS_META[normalized] ?? {
      label: status || 'Unknown',
      dot: 'bg-slate-400',
    }
  )
}

const ALERT_SEVERITY_DOT: Record<string, string> = {
  critical: 'bg-red-600',
  high: 'bg-red-500',
  medium: 'bg-amber-500',
  low: 'bg-sky-500',
  info: 'bg-slate-400',
}

function alertSeverityDot(severity: string): string {
  return ALERT_SEVERITY_DOT[severity.toLowerCase()] ?? 'bg-slate-400'
}

const LOCAL_HEALTH_META: Record<string, { label: string; dot: string }> = {
  healthy: { label: 'Healthy', dot: 'bg-emerald-500' },
  starting: { label: 'Starting', dot: 'bg-sky-500' },
  restarting: { label: 'Restarting', dot: 'bg-amber-500' },
  error: { label: 'Error', dot: 'bg-red-500' },
  stopped: { label: 'Stopped', dot: 'bg-slate-500' },
}

function localHealthMeta(value: string | undefined): { label: string; dot: string } {
  return LOCAL_HEALTH_META[(value || '').toLowerCase()] ?? { label: 'Unknown', dot: 'bg-slate-500' }
}

const BACKEND_STATE_META: Record<string, { label: string; dot: string }> = {
  online: { label: 'Online', dot: 'bg-emerald-500' },
  unreachable: { label: 'Unreachable', dot: 'bg-amber-500' },
  unknown: { label: 'Unknown', dot: 'bg-slate-500' },
}

function backendStateMeta(value: string | undefined): { label: string; dot: string } {
  return (
    BACKEND_STATE_META[(value || '').toLowerCase()] ?? {
      label: 'Unknown',
      dot: 'bg-slate-500',
    }
  )
}

function Row({
  title,
  subtitle,
  meta,
  dot,
}: {
  title: string
  subtitle?: string | null
  meta: string
  dot?: string
}) {
  return (
    <div className="flex items-start gap-3 py-3">
      {dot && <span className={`w-2 h-2 rounded-full mt-1.5 flex-shrink-0 ${dot}`} />}
      <div className="flex-1 min-w-0">
        <p className="text-sm text-slate-200 truncate">{title}</p>
        {subtitle && <p className="text-xs text-slate-500 mt-0.5 line-clamp-2">{subtitle}</p>}
      </div>
      <span className="text-slate-600 text-xs font-mono flex-shrink-0 pt-0.5">{meta}</span>
    </div>
  )
}

export default function Logs() {
  const [logs, setLogs] = useState<AppLogEntry[]>([])
  const [agentStatus, setAgentStatus] = useState<AndroidAgentStatus | null>(null)
  const [deviceLogs, setDeviceLogs] = useState<DeviceLog[]>([])
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([])
  const [alerts, setAlerts] = useState<AlertEvent[]>([])
  const [commandHistory, setCommandHistory] = useState<CommandHistoryEntry[]>([])
  const [jobHistory, setJobHistory] = useState<JobHistoryEntry[]>([])
  const [diagnosticsGated, setDiagnosticsGated] = useState(false)
  const [commandHistoryGated, setCommandHistoryGated] = useState(false)
  const [jobHistoryGated, setJobHistoryGated] = useState(false)
  const [error, setError] = useState('')
  const localPollInFlight = useRef(false)
  const devicePollInFlight = useRef(false)

  const refresh = useCallback(async () => {
    if (localPollInFlight.current) return
    localPollInFlight.current = true
    try {
      if (isAndroidNativeAgentAvailable()) {
        const [entries, status] = await Promise.all([
          getRecentAndroidLogs(15),
          getAndroidAgentStatus().catch(() => null),
        ])
        setLogs(entries)
        setAgentStatus(status)
        setError('')
        return
      }
      setAgentStatus(null)
      const getRecentLogs = window.electronAPI?.app.getRecentLogs
      if (!getRecentLogs) {
        setError('Application logs are available in the desktop app.')
        return
      }
      setLogs(await getRecentLogs(15))
      setError('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load logs')
    } finally {
      localPollInFlight.current = false
    }
  }, [])

  const refreshDeviceLogs = useCallback(async (deviceId: string, apiKey: string) => {
    try {
      setDeviceLogs(await fetchDeviceLogs(deviceId, apiKey, DEVICE_LOG_LIMIT))
      setDiagnosticsGated(false)
    } catch (err) {
      setDiagnosticsGated(err instanceof ApiError && err.status === 403)
    }
  }, [])

  const refreshAuditEvents = useCallback(async (deviceId: string, apiKey: string) => {
    try {
      setAuditEvents(await fetchDeviceAuditEvents(deviceId, apiKey, 50))
    } catch (err) {
      setDiagnosticsGated(err instanceof ApiError && err.status === 403)
    }
  }, [])

  const refreshAlerts = useCallback(async (deviceId: string, apiKey: string) => {
    try {
      setAlerts(await fetchDeviceAlerts(deviceId, apiKey, 50))
    } catch (err) {
      setDiagnosticsGated(err instanceof ApiError && err.status === 403)
    }
  }, [])

  const refreshCommandHistory = useCallback(async (deviceId: string, apiKey: string) => {
    try {
      setCommandHistory(await fetchDeviceCommandHistory(deviceId, apiKey, 50))
      setCommandHistoryGated(false)
    } catch (err) {
      // A 403 means the Manage tier (root_access on desktop, manage_access on
      // Android) has not been granted for this device.
      setCommandHistoryGated(err instanceof ApiError && err.status === 403)
    }
  }, [])

  const refreshJobHistory = useCallback(async (deviceId: string, apiKey: string) => {
    try {
      setJobHistory(await fetchDeviceJobHistory(deviceId, apiKey, 50))
      setJobHistoryGated(false)
    } catch (err) {
      // A 403 means the Monitor tier has not been granted for this device.
      setJobHistoryGated(err instanceof ApiError && err.status === 403)
    }
  }, [])

  useEffect(() => {
    const initialRefresh = setTimeout(refresh, 0)
    const poll = setInterval(refresh, APP_EVENTS_POLL_MS)
    return () => {
      clearTimeout(initialRefresh)
      clearInterval(poll)
    }
  }, [refresh])

  const devicePoller = useCallback(async () => {
    if (devicePollInFlight.current) return
    devicePollInFlight.current = true
    try {
      const [deviceId, apiKey] = await Promise.all([
        credentialStorage.getDeviceId(),
        credentialStorage.getApiKey(),
      ])
      if (!deviceId || !apiKey) return
      await Promise.all([
        refreshDeviceLogs(deviceId, apiKey),
        refreshAuditEvents(deviceId, apiKey),
        refreshAlerts(deviceId, apiKey),
        refreshCommandHistory(deviceId, apiKey),
        refreshJobHistory(deviceId, apiKey),
      ])
    } finally {
      devicePollInFlight.current = false
    }
  }, [
    refreshDeviceLogs,
    refreshAuditEvents,
    refreshAlerts,
    refreshCommandHistory,
    refreshJobHistory,
  ])

  useEffect(() => {
    const initialRefresh = setTimeout(devicePoller, 0)
    const poll = setInterval(devicePoller, LOGS_POLL_MS)
    return () => {
      clearTimeout(initialRefresh)
      clearInterval(poll)
    }
  }, [devicePoller])

  // Android WebView timers can be throttled while the app is backgrounded.
  // Refresh immediately when the page becomes visible again.
  useEffect(() => {
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        void refresh()
        void devicePoller()
      }
    }
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => document.removeEventListener('visibilitychange', onVisibilityChange)
  }, [refresh, devicePoller])

  return (
    <div className="h-screen bg-slate-900 flex items-center justify-center p-4 font-sans overflow-hidden">
      <div className="w-full max-w-sm h-full bg-slate-800 rounded-2xl shadow-2xl border border-slate-700 flex flex-col overflow-hidden">
        {/* Header — stays fixed */}
        <div className="flex items-center justify-between px-5 pt-5 pb-3 border-b border-slate-700 shrink-0">
          <div>
            <h1 className="text-slate-100 font-bold text-base tracking-wide">HOMEPOT Agent</h1>
            <p className="text-slate-500 text-xs">Application Logs</p>
          </div>
          <div className="w-8 h-8 rounded-full bg-slate-700 border border-slate-600 flex items-center justify-center">
            <span className="text-base"><Icon name="logs" /></span>
          </div>
        </div>

        {/* Error banner */}
        {error && (
          <div className="px-5 pt-3 shrink-0">
            <div className="bg-red-950 border border-red-800 rounded-lg px-4 py-2.5">
              <p className="text-xs text-red-300">{error}</p>
            </div>
          </div>
        )}

        {/* Content — scrollable logs, header + tab bar stay fixed */}
        <div className="px-5 py-2 flex-1 overflow-y-auto min-h-0 logs-scroll">
          {agentStatus && (
            <div
              className="mb-2 mt-2 rounded-lg border border-slate-700 bg-slate-900/60 px-3 py-2"
              data-testid="android-local-health"
            >
              <div className="flex items-center justify-between gap-3">
                <span className="text-slate-500 text-[10px] font-medium uppercase tracking-widest">
                  Local Agent
                </span>
                <span className="flex items-center gap-1.5 text-xs text-slate-200">
                  <span
                    className={`w-2 h-2 rounded-full ${localHealthMeta(agentStatus.localHealth).dot}`}
                  />
                  {localHealthMeta(agentStatus.localHealth).label}
                </span>
              </div>
              <div className="mt-1 flex items-center justify-between gap-3 text-[11px]">
                <span className="flex items-center gap-1.5 text-slate-400">
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${backendStateMeta(agentStatus.backendReachability).dot}`}
                  />
                  Backend: {backendStateMeta(agentStatus.backendReachability).label}
                </span>
                {agentStatus.restartCount > 0 && (
                  <span className="text-slate-500">Restarts: {agentStatus.restartCount}</span>
                )}
              </div>
              {agentStatus.lastRuntimeError && (
                <p className="mt-1 text-[11px] text-amber-300 break-words">
                  Last restart: {agentStatus.lastRuntimeError}
                </p>
              )}
              {agentStatus.backendReachability === 'unreachable' && agentStatus.lastBackendError && (
                <p className="mt-1 text-[11px] text-slate-500 break-words">
                  Backend detail: {agentStatus.lastBackendError}
                </p>
              )}
            </div>
          )}
          {(diagnosticsGated || jobHistoryGated) && (
            <p className="text-slate-500 text-xs italic pb-2 pt-2">
              Device diagnostics are hidden — grant Monitor access to this device to view
              alerts, logs, audit activity, and job history.
            </p>
          )}
          {alerts.length > 0 && (
            <>
              <p className="text-slate-500 text-xs font-medium mb-1 uppercase tracking-widest pt-2">
                Alerts
              </p>
              {alerts.map(alert => (
                <Row
                  key={`alert-${alert.id}`}
                  title={alert.title}
                  subtitle={`${alert.category} · ${alert.status}${alert.description ? ` — ${alert.description}` : ''}`}
                  meta={formatTime(alert.timestamp)}
                  dot={alertSeverityDot(alert.severity)}
                />
              ))}
              <div className="border-t border-slate-700 my-2" />
            </>
          )}
          {commandHistoryGated && (
            <p className="text-slate-500 text-xs italic pb-2 pt-2">
              Command history is hidden — grant Manage access to this device to view it.
            </p>
          )}
          {commandHistory.length > 0 && (
            <>
              <p className="text-slate-500 text-xs font-medium mb-1 uppercase tracking-widest pt-2">
                Command History
              </p>
              {commandHistory.map(entry => {
                const statusMeta = commandStatusMeta(entry.status)
                return (
                  <Row
                    key={`command-${entry.command_id}`}
                    title={formatEventType(entry.command_type)}
                    subtitle={
                      entry.payload
                        ? `${Object.keys(entry.payload).length} parameters · ${statusMeta.label}`
                        : statusMeta.label
                    }
                    meta={formatTime(entry.created_at)}
                    dot={statusMeta.dot}
                  />
                )
              })}
              <div className="border-t border-slate-700 my-2" />
            </>
          )}
          {commandHistoryGated && commandHistory.length === 0 && (
            <>
              <p className="text-slate-500 text-xs font-medium mb-1 uppercase tracking-widest pt-2">
                Command History
              </p>
              <Row
                title="Manage access not granted"
                subtitle="Grant Manage access to view command history."
                meta=""
                dot="bg-slate-500"
              />
              <div className="border-t border-slate-700 my-2" />
            </>
          )}
          {jobHistory.length > 0 && (
            <>
              <p className="text-slate-500 text-xs font-medium mb-1 uppercase tracking-widest pt-2">
                Job History
              </p>
              {jobHistory.map(job => {
                const statusMeta = jobStatusMeta(job.status)
                return (
                  <Row
                    key={`job-${job.job_id}`}
                    title={formatEventType(job.action)}
                    subtitle={
                      job.description
                        ? `${statusMeta.label} · ${job.description}`
                        : `${job.priority} priority · ${statusMeta.label}`
                    }
                    meta={formatTime(job.completed_at ?? job.created_at)}
                    dot={statusMeta.dot}
                  />
                )
              })}
              <div className="border-t border-slate-700 my-2" />
            </>
          )}
          {auditEvents.length > 0 && (
            <>
              <p className="text-slate-500 text-xs font-medium mb-1 uppercase tracking-widest pt-2">
                Audit Trail
              </p>
              {auditEvents.map(event => (
                <Row
                  key={`audit-${event.id}`}
                  title={formatEventType(event.event_type)}
                  subtitle={event.description}
                  meta={formatTime(event.created_at)}
                  dot="bg-violet-500"
                />
              ))}
              <div className="border-t border-slate-700 my-2" />
            </>
          )}
          {deviceLogs.length > 0 && (
            <>
              <p className="text-slate-500 text-xs font-medium mb-1 uppercase tracking-widest pt-2">
                Device Logs
              </p>
              {deviceLogs.map(log => (
                <Row
                  key={`device-${log.id}`}
                  title={log.error_message}
                  subtitle={`${log.category} · code ${log.error_code ?? '—'}${log.resolved ? ' · resolved' : ''}`}
                  meta={formatTime(log.timestamp)}
                  dot={severityDot(log.severity)}
                />
              ))}
              <div className="border-t border-slate-700 my-2" />
            </>
          )}
          <p className="text-slate-500 text-xs font-medium mb-1 uppercase tracking-widest">
            Application Events
          </p>
          {logs.length === 0 ? (
            <p className="text-center text-slate-600 text-sm py-8">No application events yet.</p>
          ) : (
            logs.map(log => (
              <Row
                key={log.id}
                title={log.message}
                subtitle={`${log.category} · ${log.level}`}
                meta={formatTime(log.timestamp)}
                dot={severityDot(log.level)}
              />
            ))
          )}
        </div>

        {/* Tab Bar */}
        <TabBar />
      </div>
    </div>
  )
}
