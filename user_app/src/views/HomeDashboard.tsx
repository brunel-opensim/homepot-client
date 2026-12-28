import { useState, useEffect, useRef } from 'react'
import AppFrame, { CenterScreen } from '../components/AppFrame'
import Icon, { type IconName } from '../components/Icon'
import GaugeRing from '../components/GaugeRing'
import MetricsHistoryChart from '../components/MetricsHistoryChart'
import { credentialStorage } from '../services/credentialStorage'
import { fetchDeviceStatus, fetchDeviceMetrics, fetchDeviceMetricsHistory, fetchPermissions } from '../services/api'
import { getCachedTelemetry, setCachedTelemetry } from '../services/telemetryCache'
import { MONITOR_KEYS, onPermissionsChanged, resolveManageKey } from '../services/permissionsEvents'
import type { DeviceStatus, DeviceMetrics } from '../services/api'
import { PERMISSIONS_POLL_MS } from '../config/polling'
import { ANDROID_BROWSER_NO_AGENT_NOTE, ANDROID_SHELL_NOTE } from '../config/platformNotes'
import { isAndroidAppShell } from '../utils/deviceOsDetection'
import { isAndroidNativeAgentAvailable } from '../services/androidAgentAvailability'
import type { DesktopAgentHealth } from '../services/agentLocalHealth'
import { useDesktopAgentHealth } from '../hooks/useDesktopAgentHealth'

function formatUptime(totalSeconds: number | null): string {
  if (totalSeconds === null || totalSeconds === undefined) return '—'
  const hours = Math.floor(totalSeconds / 3600)
  const minutes = Math.floor((totalSeconds % 3600) / 60)
  if (hours === 0) return `${minutes}m`
  return `${hours}h ${minutes}m`
}

function formatHeartbeat(iso: string | null): string {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleTimeString('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
  } catch {
    return '—'
  }
}

// Radar-ping "connecting" indicator: concentric rings expand outward from a
// solid centre dot, like a sonar ping. Honest — it signals "searching" without
// implying fake intermediate stages.
function RadarPing() {
  return (
    <span className="relative inline-flex h-5 w-5 items-center justify-center">
      <span className="absolute inline-flex h-full w-full rounded-full bg-amber-400/30 animate-ping" />
      <span className="absolute inline-flex h-3 w-3 rounded-full bg-amber-400/40 animate-ping [animation-delay:300ms]" />
      <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-amber-400" />
    </span>
  )
}

// "Status LED" for the settled online/offline states, matching the RadarPing
// centre dot. Uses a plain coloured dot instead of a checkmark or cross glyph,
// so the badge stays readable without a status glyph. The caller supplies the
// colour and animation (online pulses, offline stays solid).
function StatusDot({ className }: { className: string }) {
  return <span className={`inline-flex h-2.5 w-2.5 rounded-full ${className}`} />
}

// Real, honest connection checklist — each step lights up only when the
// corresponding signal has actually arrived from the backend.
function ConnectionChecklist({
  deviceId,
  status,
  connectivity,
}: {
  deviceId: string | null
  status: DeviceStatus | null
  connectivity: string
}) {
  const steps = [
    { label: 'Device enrolled', done: !!deviceId },
    { label: 'Agent reporting', done: status !== null },
    { label: 'First heartbeat', done: connectivity === 'online' },
  ]
  return (
    <div className="px-5 pt-2">
      <div className="rounded-xl border border-amber-900/60 bg-amber-950/40 p-3 space-y-1.5">
        {steps.map((step) => (
          <div key={step.label} className="flex items-center gap-2 text-xs">
            <span
              className={
                step.done
                  ? 'text-emerald-400 font-bold'
                  : 'text-amber-400/60'
              }
            >
              {step.done ? 'Done' : 'Pending'}
            </span>
            <span
              className={
                step.done
                  ? 'text-slate-200'
                  : 'text-slate-500'
              }
            >
              {step.label}
            </span>
            {!step.done && step.label === 'First heartbeat' && (
              <span className="ml-auto text-[10px] text-amber-400/70 animate-pulse">
                waiting…
              </span>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}

// Pick a device-representing icon for the header, based on the device type.
function deviceIcon(deviceType: string | null): IconName {
  const t = (deviceType || '').toLowerCase()
  if (t.includes('tablet')) return 'tablet'
  if (t.includes('phone')) return 'smartphone'
  if (t.includes('scanner') || t.includes('mobile')) return 'smartphone'
  if (t.includes('kiosk')) return 'monitor'
  if (t.includes('virtual')) return 'laptop'
  return 'monitor' // desktop, pos_terminal, and default
}

const STATUS_STYLES = {
  online: {
    card: 'bg-emerald-950 border border-emerald-800',
    circle: 'border-emerald-400 bg-emerald-900',
    text: 'text-emerald-400',
    label: 'SECURE — ONLINE',
    dot: 'bg-emerald-400 animate-pulse',
  },
  connecting: {
    card: 'bg-amber-950 border border-amber-800',
    circle: 'border-amber-400 bg-amber-900',
    text: 'text-amber-400',
    label: 'CONNECTING…',
    dot: 'bg-amber-400 animate-pulse',
  },
  serverUnreachable: {
    card: 'bg-amber-950 border border-amber-800',
    circle: 'border-amber-400 bg-amber-900',
    text: 'text-amber-400',
    label: 'SERVER UNREACHABLE — AGENT HEALTHY',
    dot: 'bg-amber-400 animate-pulse',
  },
  offline: {
    card: 'bg-red-950 border border-red-800',
    circle: 'border-red-400 bg-red-900',
    text: 'text-red-400',
    label: 'OFFLINE',
    dot: 'bg-red-500',
  },
}

function statusStylesFor(isOnline: boolean, isConnecting: boolean) {
  if (isOnline) return STATUS_STYLES.online
  return isConnecting ? STATUS_STYLES.connecting : STATUS_STYLES.offline
}

function resolveHomeStatusPresentation({
  backendOnline,
  isConnecting,
  serverUnreachable,
  localAgent,
}: {
  backendOnline: boolean
  isConnecting: boolean
  serverUnreachable: boolean
  localAgent: DesktopAgentHealth | null
}) {
  const localAgentHealthy = localAgent?.healthy === true
  const localAgentDown =
    localAgent !== null &&
    (localAgent.status === 'stopped' || localAgent.status === 'unknown')
  const isOnline = backendOnline && !localAgentDown
  const showServerUnreachableAgentHealthy =
    !isOnline && serverUnreachable && localAgentHealthy
  const showOfflineAgentDown = !isOnline && localAgentDown
  const showConnectingIndicator =
    isConnecting && !showServerUnreachableAgentHealthy && !showOfflineAgentDown
  const statusStyles = showServerUnreachableAgentHealthy
    ? STATUS_STYLES.serverUnreachable
    : showOfflineAgentDown
      ? STATUS_STYLES.offline
      : statusStylesFor(isOnline, isConnecting)
  return { isOnline, statusStyles, showConnectingIndicator }
}

function isHeartbeatStale(status: DeviceStatus | null): boolean {
  const lastHeartbeatAt = status?.last_heartbeat_at ?? null
  if (!lastHeartbeatAt) return true
  return Date.now() - new Date(lastHeartbeatAt).getTime() > 90_000
}

function isOfflineState({
  browserOnline,
  statusCheckFailedAt,
  status,
  heartbeatStale,
  connectivity,
  lifecycle,
  recentlyResumed,
}: {
  browserOnline: boolean
  statusCheckFailedAt: number | null
  status: DeviceStatus | null
  heartbeatStale: boolean
  connectivity: string
  lifecycle: string
  recentlyResumed: boolean
}): boolean {
  if (!browserOnline) return true
  if (statusCheckFailedAt !== null) return status !== null && heartbeatStale
  const recentlySeen = lifecycle === 'active' && !heartbeatStale
  const recentlyResumedOffline =
    lifecycle === 'active' && connectivity === 'offline' && recentlyResumed
  return connectivity === 'offline' && !recentlySeen && !recentlyResumedOffline
}

function resolveDisplayState({
  browserOnline,
  connectivity,
  lifecycle,
  status,
  statusCheckFailedAt,
  recentlyResumed,
}: {
  browserOnline: boolean
  connectivity: string
  lifecycle: string
  status: DeviceStatus | null
  statusCheckFailedAt: number | null
  recentlyResumed: boolean
}) {
  const heartbeatStale = isHeartbeatStale(status)
  const statusUnreachable = statusCheckFailedAt !== null || !browserOnline
  const isOnline = connectivity === 'online' && !statusUnreachable
  const isOffline = isOfflineState({
    browserOnline,
    statusCheckFailedAt,
    status,
    heartbeatStale,
    connectivity,
    lifecycle,
    recentlyResumed,
  })
  return { isOnline, isOffline, isConnecting: !isOnline && !isOffline }
}

function monitorAccessGranted(permissions: Record<string, boolean> | null): boolean {
  return !!permissions && MONITOR_KEYS.every((key) => permissions[key] === true)
}

function manageAccessGranted(
  permissions: Record<string, boolean> | null,
  capabilities: Record<string, boolean> | null,
): boolean {
  return !!permissions && permissions[resolveManageKey(capabilities)] === true
}

function shouldShowAccessPrompt(
  isOnline: boolean,
  permissions: Record<string, boolean> | null,
  capabilities: Record<string, boolean> | null,
): boolean {
  if (!isOnline || permissions === null) return false
  return !(monitorAccessGranted(permissions) && manageAccessGranted(permissions, capabilities))
}

function mergeHistoryWithMetrics(history: DeviceMetrics[], metrics: DeviceMetrics | null) {
  const merged = Array.isArray(history) ? [...history] : []
  if (!metrics || merged.length === 0) return merged
  const last = merged[merged.length - 1]
  const isNewer =
    !last.timestamp ||
    !metrics.timestamp ||
    new Date(metrics.timestamp) > new Date(last.timestamp)
  if (isNewer) {
    merged.push(metrics)
  } else {
    merged[merged.length - 1] = metrics
  }
  return merged
}

function StatusSummary({
  statusStyles,
  isConnecting,
  showAccessPrompt,
}: {
  statusStyles: (typeof STATUS_STYLES)[keyof typeof STATUS_STYLES]
  isConnecting: boolean
  showAccessPrompt: boolean
}) {
  return (
    <div className="px-5 pt-4">
      <div className={`w-full rounded-xl p-4 flex items-center gap-3 ${statusStyles.card}`}>
        <div
          className={`w-10 h-10 rounded-full flex items-center justify-center border-2 flex-shrink-0 ${statusStyles.circle}`}
        >
          {isConnecting ? <RadarPing /> : <StatusDot className={statusStyles.dot} />}
        </div>
        <div>
          <p className={`font-bold text-sm ${statusStyles.text}`}>{statusStyles.label}</p>
          {showAccessPrompt && (
            <p className="text-[11px] text-emerald-100/80 mt-0.5 leading-snug">
              Grant Monitor &amp; Manage access from the Perms page to enable telemetry.
            </p>
          )}
        </div>
      </div>
    </div>
  )
}

function LocalAgentHealthNote({
  localAgent,
  serverUnreachable,
}: {
  localAgent: DesktopAgentHealth
  serverUnreachable: boolean
}) {
  const message = localAgent.healthy
    ? serverUnreachable
      ? 'Local agent is healthy; the Dashboard server cannot be reached. It will report again when connectivity returns.'
      : 'Local agent is healthy; waiting for the Dashboard to receive its next heartbeat.'
    : localAgent.status === 'starting'
      ? 'Local agent is starting.'
      : localAgent.status === 'restarting'
        ? 'Local agent is restarting.'
        : 'Local agent is not running on this device. Check Settings or Logs, then restart the agent.'
  const tone = localAgent.healthy
    ? 'border-amber-900/60 bg-amber-950/40 text-amber-200'
    : 'border-red-900/60 bg-red-950/40 text-red-200'
  return (
    <div className="px-5 pt-2">
      <p className={`rounded-lg border p-3 text-xs ${tone}`}>{message}</p>
    </div>
  )
}

function AndroidGuidance({
  androidShell,
  isOnline,
  androidNote,
}: {
  androidShell: boolean
  isOnline: boolean
  androidNote: string
}) {
  if (!androidShell || isOnline) return null
  return (
    <div className="px-5 pt-2">
      <p className="rounded-lg border border-amber-900/60 bg-amber-950/40 p-3 text-xs text-amber-200">
        {androidNote}
      </p>
    </div>
  )
}

function SuspendedBanner({ lifecycle }: { lifecycle: string }) {
  if (lifecycle !== 'suspended') return null
  return (
    <div className="px-5 pt-3">
      <div className="bg-orange-950 border border-orange-800 rounded-xl p-3 text-center">
        <p className="text-orange-400 text-xs font-medium">DEVICE SUSPENDED</p>
        <p className="text-orange-300 text-xs mt-1">
          Contact your administrator to resume service.
        </p>
      </div>
    </div>
  )
}

function ResourceUsage({ metrics }: { metrics: DeviceMetrics | null }) {
  return (
    <div className="px-5 pt-5">
      <p className="text-slate-500 text-xs font-medium mb-3 uppercase tracking-widest">
        Device Resource Usage
      </p>
      <div className="flex justify-around">
        <GaugeRing label="CPU" value={metrics?.cpu_percent ?? 0} color="#10b981" />
        <GaugeRing label="Memory" value={metrics?.memory_percent ?? 0} color="#f59e0b" />
        <GaugeRing label="Disk" value={metrics?.disk_percent ?? 0} color="#3b82f6" />
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2">
        <div className="bg-slate-700 rounded-lg px-3 py-2 flex items-center justify-between">
          <span className="text-slate-400 text-xs">Network</span>
          <span className="text-slate-200 text-xs font-mono">
            {metrics?.network_latency_ms != null
              ? `${metrics.network_latency_ms.toFixed(1)}ms`
              : '—'}
          </span>
        </div>
        <div className="bg-slate-700 rounded-lg px-3 py-2 flex items-center justify-between">
          <span className="text-slate-400 text-xs">Uptime</span>
          <span className="text-slate-200 text-xs font-mono">
            {formatUptime(metrics?.uptime_seconds ?? null)}
          </span>
        </div>
      </div>
    </div>
  )
}

function HistoryCharts({
  history,
  metrics,
}: {
  history: DeviceMetrics[]
  metrics: DeviceMetrics | null
}) {
  const mergedHistory = mergeHistoryWithMetrics(history, metrics)
  if (mergedHistory.length === 0) return null
  return (
    <div className="px-5 pt-5">
      <p className="text-slate-500 text-xs font-medium mb-3 uppercase tracking-widest">History</p>
      <div className="flex justify-around items-end">
        <MetricsHistoryChart
          label="CPU"
          color="#10b981"
          values={mergedHistory.map((s) => s.cpu_percent)}
        />
        <MetricsHistoryChart
          label="Memory"
          color="#f59e0b"
          values={mergedHistory.map((s) => s.memory_percent)}
        />
        <MetricsHistoryChart
          label="Disk"
          color="#3b82f6"
          values={mergedHistory.map((s) => s.disk_percent)}
        />
      </div>
    </div>
  )
}

function HeartbeatRow({ lastHeartbeatAt }: { lastHeartbeatAt: string | null }) {
  return (
    <div className="px-5 pt-4 pb-5">
      <div className="w-full bg-slate-700 rounded-lg px-4 py-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="w-2 h-2 rounded-full bg-red-400 animate-pulse" aria-hidden="true" />
          <span className="text-slate-400 text-xs font-medium">Heartbeat</span>
        </div>
        <span className="text-slate-200 text-xs font-mono">{formatHeartbeat(lastHeartbeatAt)}</span>
      </div>
    </div>
  )
}

export default function HomeDashboard() {
  const [deviceName, setDeviceName] = useState('My Device')
  const [deviceId, setDeviceId] = useState<string | null>(null)
  const [deviceType, setDeviceType] = useState<string | null>(null)
  const [status, setStatus] = useState<DeviceStatus | null>(null)
  const [metrics, setMetrics] = useState<DeviceMetrics | null>(null)
  const [history, setHistory] = useState<DeviceMetrics[]>([])
  const [devicePermissions, setDevicePermissions] = useState<Record<string, boolean> | null>(null)
  const [deviceCapabilities, setDeviceCapabilities] = useState<Record<string, boolean> | null>(null)
  const [recentlyResumed, setRecentlyResumed] = useState(false)
  // Set when the last status request failed. The app must not keep showing a
  // cached "SECURE — ONLINE" badge after the device loses its internet
  // connection: without this, a failed poll silently leaves the previous
  // status on screen forever.
  const [statusCheckFailedAt, setStatusCheckFailedAt] = useState<number | null>(null)
  const [browserOnline, setBrowserOnline] = useState(() =>
    typeof navigator === 'undefined' ? true : navigator.onLine,
  )
  const localAgent = useDesktopAgentHealth()
  const deviceIdRef = useRef<string | null>(null)
  const apiKeyRef = useRef<string | null>(null)
  const prevLifecycleRef = useRef<string | null>(null)

  useEffect(() => {
    Promise.all([
      credentialStorage.getDeviceId(),
      credentialStorage.getApiKey(),
      credentialStorage.getMetadata('device_name'),
      credentialStorage.getMetadata('device_type'),
    ]).then(([did, key, name, type]) => {
      if (did) { setDeviceId(did); deviceIdRef.current = did }
      if (key) apiKeyRef.current = key
      if (name) setDeviceName(name)
      if (type) setDeviceType(type)
    })
  }, [])

  useEffect(() => {
    const handleOnline = () => setBrowserOnline(true)
    const handleOffline = () => setBrowserOnline(false)
    window.addEventListener('online', handleOnline)
    window.addEventListener('offline', handleOffline)
    return () => {
      window.removeEventListener('online', handleOnline)
      window.removeEventListener('offline', handleOffline)
    }
  }, [])

  useEffect(() => {
    async function fetchStatus() {
      const dId = deviceIdRef.current
      const aKey = apiKeyRef.current
      if (!dId || !aKey) return
      try {
        const fresh = await fetchDeviceStatus(dId, aKey)
        setStatusCheckFailedAt(null)
        if (
          prevLifecycleRef.current === 'suspended' &&
          fresh.lifecycle_state === 'active' &&
          fresh.connectivity_state === 'offline'
        ) {
          setRecentlyResumed(true)
        }
        prevLifecycleRef.current = fresh.lifecycle_state
        if (fresh.connectivity_state === 'online') setRecentlyResumed(false)
        setStatus(fresh)
        const cached = getCachedTelemetry(dId)
        setCachedTelemetry(dId, fresh, cached?.metrics ?? null)
      } catch {
        // Keep the last known values on screen, but remember that the backend
        // could not be reached so the badge can drop out of ONLINE.
        setStatusCheckFailedAt(Date.now())
      }
    }
    async function fetchMetrics() {
      const dId = deviceIdRef.current
      const aKey = apiKeyRef.current
      if (!dId || !aKey) return
      try {
        const fresh = await fetchDeviceMetrics(dId, aKey)
        setMetrics(fresh)
        const cached = getCachedTelemetry(dId)
        setCachedTelemetry(dId, cached?.status ?? null, fresh)
      } catch {
        // silently degrade
      }
    }
    async function fetchHistory() {
      const dId = deviceIdRef.current
      const aKey = apiKeyRef.current
      if (!dId || !aKey) return
      try {
        const samples = await fetchDeviceMetricsHistory(dId, aKey, 60)
        setHistory(Array.isArray(samples) ? samples : [])
      } catch {
        // silently degrade
      }
    }
    async function fetchPermissionsData() {
      const dId = deviceIdRef.current
      const aKey = apiKeyRef.current
      if (!dId || !aKey) return
      try {
        const res = await fetchPermissions(dId, aKey)
        setDevicePermissions(res.permissions)
        setDeviceCapabilities(res.capabilities ?? null)
      } catch {
        // silently degrade
      }
    }
    if (!deviceIdRef.current || !apiKeyRef.current) return

    // Render any cached telemetry immediately, then refresh from the backend.
    const dId = deviceIdRef.current
    const cached = getCachedTelemetry(dId)
    if (cached) {
      if (cached.status) {
        setStatus(cached.status)
        prevLifecycleRef.current = cached.status.lifecycle_state
      }
      if (cached.metrics) setMetrics(cached.metrics)
    }

    // Poll status aggressively right after mount so the CONNECTING -> ONLINE
    // transition is noticed within ~2s instead of up to 30s; back off to 30s
    // once the device reports online (or after 30s regardless).
    const fastPollingRef = { current: true }
    const statusIntervalRef = { current: null as ReturnType<typeof setInterval> | null }
    const scheduleStatus = (delay: number) => {
      if (statusIntervalRef.current) clearInterval(statusIntervalRef.current)
      statusIntervalRef.current = setInterval(async () => {
        await fetchStatus()
      }, delay)
    }

    // Poll metrics aggressively right after mount too, so CPU/Memory/Disk/
    // Network/Uptime appear within ~2s instead of up to 15s. Back off to 15s
    // after 30s.
    const metricsIntervalRef = { current: null as ReturnType<typeof setInterval> | null }
    const scheduleMetrics = (delay: number) => {
      if (metricsIntervalRef.current) clearInterval(metricsIntervalRef.current)
      metricsIntervalRef.current = setInterval(fetchMetrics, delay)
    }

    fetchStatus()
    fetchMetrics()
    fetchHistory()
    fetchPermissionsData()
    scheduleStatus(2000)
    scheduleMetrics(2000)
    const statusSlowdown = setTimeout(() => {
      fastPollingRef.current = false
      scheduleStatus(30000)
    }, 30000)
    const metricsSlowdown = setTimeout(() => {
      scheduleMetrics(15000)
    }, 30000)
    const historyIntervalRef = { current: null as ReturnType<typeof setInterval> | null }
    const scheduleHistory = (delay: number) => {
      if (historyIntervalRef.current) clearInterval(historyIntervalRef.current)
      historyIntervalRef.current = setInterval(fetchHistory, delay)
    }
    scheduleHistory(5000)
    const historySlowdown = setTimeout(() => {
      scheduleHistory(30000)
    }, 30000)
    const permissionsInterval = setInterval(fetchPermissionsData, PERMISSIONS_POLL_MS)
    const offPermissionsChanged = onPermissionsChanged(() => {
      void fetchPermissionsData()
    })
    return () => {
      if (statusIntervalRef.current) clearInterval(statusIntervalRef.current)
      if (metricsIntervalRef.current) clearInterval(metricsIntervalRef.current)
      if (historyIntervalRef.current) clearInterval(historyIntervalRef.current)
      clearTimeout(statusSlowdown)
      clearTimeout(metricsSlowdown)
      clearTimeout(historySlowdown)
      clearInterval(permissionsInterval)
      offPermissionsChanged()
    }
  }, [deviceId])

  useEffect(() => {
    if (!recentlyResumed) return
    const timeout = setTimeout(() => setRecentlyResumed(false), 300_000)
    return () => clearTimeout(timeout)
  }, [recentlyResumed])

  const connectivity = status?.connectivity_state || 'unknown'
  const lifecycle = status?.lifecycle_state || 'unknown'
  const androidShell = isAndroidAppShell()
  const androidNote = isAndroidNativeAgentAvailable()
    ? ANDROID_SHELL_NOTE
    : ANDROID_BROWSER_NO_AGENT_NOTE
  const { isOnline: backendOnline, isConnecting } = resolveDisplayState({
    browserOnline,
    connectivity,
    lifecycle,
    status,
    statusCheckFailedAt,
    recentlyResumed,
  })
  const serverUnreachable = statusCheckFailedAt !== null || !browserOnline
  const { isOnline, statusStyles, showConnectingIndicator } = resolveHomeStatusPresentation({
    backendOnline,
    isConnecting,
    serverUnreachable,
    localAgent,
  })
  const showAccessPrompt = shouldShowAccessPrompt(isOnline, devicePermissions, deviceCapabilities)

  if (lifecycle === 'unpaired') {
    return (
      <CenterScreen cardClassName="text-center">
        <p className="text-red-400 font-bold text-lg">Device unpaired</p>
        <p className="text-slate-400 text-sm mt-2">
          This device is no longer active. Please re-enrol.
        </p>
      </CenterScreen>
    )
  }

  return (
    <AppFrame
      subtitle="Digital Security Badge"
      icon="monitor"
      headerRight={
        <div className="flex items-center gap-2">
          <span className="text-slate-300 text-sm font-medium">{deviceName}</span>
          <div className="w-8 h-8 rounded-full bg-slate-700 border border-slate-600 flex items-center justify-center text-base">
            <Icon name={deviceIcon(deviceType)} />
          </div>
        </div>
      }
    >
      <div className="flex-1 overflow-y-auto min-h-0 logs-scroll">
        <StatusSummary
          statusStyles={statusStyles}
          isConnecting={showConnectingIndicator}
          showAccessPrompt={showAccessPrompt}
        />

        {localAgent && !isOnline && (
          <LocalAgentHealthNote
            localAgent={localAgent}
            serverUnreachable={serverUnreachable}
          />
        )}

        {showConnectingIndicator && (
          <ConnectionChecklist deviceId={deviceId} status={status} connectivity={connectivity} />
        )}

        <AndroidGuidance androidShell={androidShell} isOnline={isOnline} androidNote={androidNote} />
        <SuspendedBanner lifecycle={lifecycle} />
        <ResourceUsage metrics={metrics} />
        <HistoryCharts history={history} metrics={metrics} />
        <HeartbeatRow lastHeartbeatAt={status?.last_heartbeat_at ?? null} />
      </div>
    </AppFrame>
  )
}
