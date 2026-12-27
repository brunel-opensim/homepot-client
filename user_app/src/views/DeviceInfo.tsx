import { useState, useEffect, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import AppFrame from '../components/AppFrame'
import { useApp } from '../context/AppContext'
import { credentialStorage } from '../services/credentialStorage'
import { fetchDevice, unpairDevice, ApiError } from '../services/api'
import { clearCachedTelemetry, getCachedDevice, setCachedDevice } from '../services/telemetryCache'
import type { DeviceRecord } from '../services/api'
import type { UpdateState, UpdateStatePayload } from '../types/update'
import { formatDeviceType } from '../utils/deviceType'
import { OFFLINE_CHECK_INTERVAL_MS, OFFLINE_CHECK_TIMEOUT_MS } from '../config/polling'
import { isAndroidNativeAgentAvailable } from '../services/androidAgentAvailability'
import { addAndroidAgentListener, recordAndroidAppEvent } from '../services/androidAgentEvents'
import { cleanupAndroidAgent, stopAndroidAgent } from '../services/androidAgentLifecycle'
import { checkAndroidAppUpdate, startAndroidAppUpdate } from '../services/androidAgentUpdates'

function formatOs(v: string) {
  return v.replace(/\b\w/g, c => c.toUpperCase())
}

/** True when the backend refused auth because the device is already unpaired. */
function isAlreadyUnpairedError(err: unknown): boolean {
  return (
    err instanceof ApiError &&
    err.status === 403 &&
    /lifecycle state is '(?:unpaired|retired)'/i.test(err.message)
  )
}

interface DnaRow {
  label: string
  value: string
}

type UnpairStatus = 'idle' | 'disconnecting' | 'disconnected' | 'pending-revocation' | 'error'

const ACTIVE_UPDATE_KINDS = new Set(['checking', 'downloading', 'downloaded', 'updating'])

function isUpdateInProgress(kind: string): boolean {
  return ACTIVE_UPDATE_KINDS.has(kind)
}

function shouldCheckDesktopUpdate(
  seed: { state: UpdateState; lastCheckedAt?: string | null } | null | undefined,
): boolean {
  if (!seed || isUpdateInProgress(seed.state.kind)) return false
  const last = seed.lastCheckedAt ? Date.parse(seed.lastCheckedAt) : 0
  return !Number.isFinite(last) || Date.now() - last >= 60_000
}

function androidUpdateStateFromEvent(payload: {
  status?: string
  version?: string
  message?: string
}): UpdateState | null {
  if (payload.status === 'downloading') return { kind: 'downloading', percent: 0 }
  if (payload.status === 'installing' || payload.status === 'awaiting_confirmation') {
    return {
      kind: 'updating',
      detail: payload.message || 'Confirm installation when prompted',
    }
  }
  if (payload.status === 'error') {
    return { kind: 'error', message: payload.message || 'Update failed' }
  }
  if (payload.status === 'installed') {
    return {
      kind: 'not-available',
      detail: payload.message || `Installed ${payload.version ?? ''}`.trim(),
    }
  }
  return null
}

function androidUpdateStateFromCheck(
  result: NonNullable<Awaited<ReturnType<typeof checkAndroidAppUpdate>>>,
): UpdateState {
  if (result.status === 'available') return { kind: 'available', version: result.version ?? '' }
  if (result.status === 'up-to-date') return { kind: 'not-available' }
  return { kind: 'error', message: result.message || 'Update check failed' }
}

function dnaIdentityFor(
  localDna: { hostname: string; mac: string; ip: string; platform: string } | null,
  backend: DeviceRecord | null,
  deviceName: string | null,
  deviceOs: string | null,
): { hostname: string; mac: string; ip: string; os: string } {
  if (localDna) {
    return {
      hostname: localDna.hostname,
      mac: backend?.mac_address || localDna.mac,
      ip: backend?.local_ip || localDna.ip,
      os: backend?.os_details ? formatOs(backend.os_details) : formatOs(localDna.platform),
    }
  }
  return {
    hostname: backend?.name || deviceName || 'My-Device',
    mac: backend?.mac_address || '—',
    ip: backend?.local_ip || '—',
    os: backend?.os_details ? formatOs(backend.os_details) : deviceOs ? formatOs(deviceOs) : 'Web',
  }
}

function buildDnaRows({
  localDna,
  backend,
  deviceName,
  siteId,
  deviceType,
  deviceOs,
  version,
}: {
  localDna: { hostname: string; mac: string; ip: string; platform: string } | null
  backend: DeviceRecord | null
  deviceName: string | null
  siteId: string | null
  deviceType: string | null
  deviceOs: string | null
  version: string
}): DnaRow[] {
  const identity = dnaIdentityFor(localDna, backend, deviceName, deviceOs)
  const lifecycle = backend?.lifecycle_state
    ? backend.lifecycle_state.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
    : null
  const rows: DnaRow[] = [
    { label: 'Hostname', value: identity.hostname },
    { label: 'Site ID', value: backend?.site_id || siteId || '—' },
    {
      label: 'Device Role',
      value: backend?.device_role || backend?.device_type
        ? formatDeviceType((backend?.device_role || backend?.device_type) as string)
        : deviceType
          ? formatDeviceType(deviceType)
          : 'POS Terminal',
    },
    { label: 'MAC Addr', value: identity.mac },
    { label: 'Local IP', value: identity.ip },
    { label: 'OS', value: identity.os },
  ]
  if (lifecycle) rows.push({ label: 'Lifecycle', value: lifecycle })
  rows.push({ label: 'Agent Ver', value: version })
  return rows
}

/** Best-effort "check with the Dashboard": poll the device record until the
 *  server reports connectivity OFFLINE. Stops early on a fetch error (the
 *  dashboard is unreachable — the later unpair response is authoritative). */
async function waitForOffline(deviceId: string, apiKey: string): Promise<boolean> {
  const deadline = Date.now() + OFFLINE_CHECK_TIMEOUT_MS
  while (Date.now() < deadline) {
    try {
      const record = await fetchDevice(deviceId, apiKey)
      if (record.connectivity_state === 'offline') return true
    } catch {
      return false
    }
    await new Promise((resolve) => setTimeout(resolve, OFFLINE_CHECK_INTERVAL_MS))
  }
  return false
}

async function performUnpair(
  deviceId: string,
  apiKey: string,
  stopProcesses: () => Promise<void>,
): Promise<void> {
  let serviceMode = false
  try {
    const status = (await window.electronAPI?.agent?.status()) as { mode?: string } | undefined
    serviceMode = status?.mode === 'service'
  } catch {
    // Fall back to the child-process flow.
  }

  if (!serviceMode) {
    await stopProcesses()
    await waitForOffline(deviceId, apiKey)
  }

  const ack = await unpairDevice(deviceId, apiKey, {
    reason: 'User-initiated unpair from device settings',
    idempotencyKey: `unpair-${deviceId}`,
  })
  if (!ack.confirmed) {
    throw new ApiError('The Dashboard could not confirm the disconnect. Please retry.', 202)
  }
}

async function resolveUnpairFailure(
  err: unknown,
  deviceId: string,
  completeTeardown: () => Promise<void>,
): Promise<{ status: Exclude<UnpairStatus, 'idle' | 'disconnecting'>; error?: string }> {
  if (isAlreadyUnpairedError(err)) {
    clearCachedTelemetry(deviceId)
    await completeTeardown()
    return { status: 'disconnected' }
  }
  if (err instanceof ApiError && err.status >= 500) {
    clearCachedTelemetry(deviceId)
    await completeTeardown()
    return { status: 'pending-revocation' }
  }
  if (err instanceof ApiError) return { status: 'error', error: err.message }
  clearCachedTelemetry(deviceId)
  await completeTeardown()
  return { status: 'pending-revocation' }
}

function DeviceDnaSection({ rows }: { rows: DnaRow[] }) {
  return (
    <div className="px-5 pt-4">
      <p className="text-slate-500 text-xs font-medium uppercase tracking-widest mb-2">Device DNA</p>
      <div className="bg-slate-700 rounded-xl overflow-hidden border border-slate-600">
        {rows.map((row, index) => (
          <div
            key={row.label}
            className={`flex items-center justify-between px-4 py-2.5 ${
              index < rows.length - 1 ? 'border-b border-slate-600' : ''
            }`}
          >
            <span className="text-slate-400 text-xs w-20">{row.label}</span>
            <span className="text-slate-200 text-xs font-medium font-mono text-right flex-1">
              {row.value}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

function LaunchSettingsSection({
  supported,
  enabled,
  onToggle,
}: {
  supported: boolean
  enabled: boolean
  onToggle: (enabled: boolean) => void
}) {
  if (!supported) return null
  return (
    <div className="px-5 pt-4">
      <p className="text-slate-500 text-xs font-medium uppercase tracking-widest mb-2">
        Launch Settings
      </p>
      <div className="bg-slate-700 rounded-xl border border-slate-600 p-4 flex items-center justify-between gap-3">
        <div className="flex-1">
          <p className="text-slate-200 text-xs font-medium">Start at login</p>
          <p className="text-slate-400 text-xs mt-0.5">
            {enabled
              ? 'The agent resumes automatically after this device restarts'
              : 'Opened manually — a reboot leaves the device offline until launched'}
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-label="Start at login"
          aria-checked={enabled}
          onClick={() => onToggle(!enabled)}
          className={`relative w-12 h-6 rounded-full p-1 transition-colors shrink-0 ${
            enabled ? 'bg-teal-600' : 'bg-slate-500'
          }`}
        >
          <span
            className={`block w-4 h-4 rounded-full bg-white transition-transform ${
              enabled ? 'translate-x-6' : 'translate-x-0'
            }`}
          />
        </button>
      </div>
    </div>
  )
}

function UpdateErrorCard({
  updateState,
  appVersion,
  onRetry,
}: {
  updateState: Extract<UpdateState, { kind: 'disabled' | 'error' }>
  appVersion: string
  onRetry: () => void
}) {
  const isError = updateState.kind === 'error'
  const title = isError
    ? 'Update check failed'
    : 'Automatic updates are not enabled for this build'
  const detail = isError ? updateState.message : updateState.reason
  return (
    <div
      className={`flex flex-col gap-2 rounded-xl p-3 ${
        isError ? 'bg-red-950 border border-red-800' : 'bg-slate-800 border border-slate-600'
      }`}
    >
      <p
        className={`text-xs font-medium text-center ${
          isError ? 'text-red-300' : 'text-slate-300'
        }`}
      >
        {title}
      </p>
      {detail && (
        <p
          className={`text-xs text-center break-words ${
            isError ? 'text-red-400' : 'text-slate-400'
          }`}
        >
          {detail}
        </p>
      )}
      <p className="text-slate-400 text-xs text-center">
        Current version {appVersion ? `v${appVersion}` : 'unknown'}
      </p>
      <button
        onClick={onRetry}
        className="w-full py-2 rounded-lg border border-slate-600 bg-slate-700 hover:bg-slate-600 text-slate-200 text-xs font-medium transition-colors"
      >
        Retry
      </button>
    </div>
  )
}

function UpdateCheckingButton() {
  return (
    <button
      disabled
      className="w-full py-2.5 rounded-lg border border-slate-600 bg-slate-700 text-slate-200 text-sm font-medium flex items-center justify-center gap-2 disabled:opacity-60"
    >
      <span className="w-4 h-4 border-2 border-slate-400 border-t-transparent rounded-full animate-spin" />
      Checking for updates…
    </button>
  )
}

function UpdateAvailableCard({
  updateState,
  onUpdateNow,
}: {
  updateState: Extract<UpdateState, { kind: 'available' }>
  onUpdateNow: () => void
}) {
  return (
    <div className="flex flex-col gap-2 bg-teal-950 border border-teal-800 rounded-xl p-3">
      <p className="text-teal-300 text-xs font-medium text-center">
        Update v{updateState.version} available
      </p>
      {updateState.detail && (
        <p className="text-teal-400 text-xs text-center break-words">{updateState.detail}</p>
      )}
      <button
        onClick={onUpdateNow}
        className="w-full py-2 rounded-lg bg-teal-600 hover:bg-teal-500 text-white text-xs font-bold transition-colors"
      >
        {updateState.channel === 'source' ? 'Update app from source' : 'Update app'}
      </button>
    </div>
  )
}

function UpdateProgressCard({
  title,
  detail,
  children,
}: {
  title: string
  detail?: string
  children?: React.ReactNode
}) {
  return (
    <div className="flex flex-col gap-2 bg-teal-950 border border-teal-800 rounded-xl p-3">
      <p className="text-teal-300 text-xs font-medium text-center flex items-center justify-center gap-2">
        <span className="w-4 h-4 border-2 border-teal-300 border-t-transparent rounded-full animate-spin" />
        {title}
      </p>
      {detail && <p className="text-teal-400 text-xs text-center break-words">{detail}</p>}
      {children}
    </div>
  )
}

function UpdateDownloadingCard({
  updateState,
}: {
  updateState: Extract<UpdateState, { kind: 'downloading' }>
}) {
  return (
    <div className="flex flex-col gap-2 bg-teal-950 border border-teal-800 rounded-xl p-4">
      <p className="text-teal-300 text-xs font-medium text-center">
        Downloading… {updateState.percent}%
      </p>
      <div className="w-full h-1.5 rounded-full bg-teal-900 overflow-hidden">
        <div
          className="h-full bg-teal-500 transition-all"
          style={{ width: `${updateState.percent}%` }}
        />
      </div>
    </div>
  )
}

function UpdateNotAvailableCard({
  updateState,
  appVersion,
  onRefresh,
}: {
  updateState: Extract<UpdateState, { kind: 'not-available' }>
  appVersion: string
  onRefresh: () => void
}) {
  return (
    <div className="flex flex-col gap-2">
      {updateState.detail && (
        <p className="text-slate-400 text-xs text-center break-words">{updateState.detail}</p>
      )}
      <div className="flex items-center justify-between gap-3 rounded-xl border border-emerald-800/60 bg-emerald-950/40 p-3">
        <div className="flex items-center gap-2">
          <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-500/20">
            <svg
              className="h-3 w-3 text-emerald-400"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <polyline points="20 6 9 17 4 12" />
            </svg>
          </span>
          <p className="text-emerald-300 text-xs font-medium leading-tight">
            Up to date
            <span className="text-slate-400 font-normal ml-1.5">· v{appVersion}</span>
          </p>
        </div>
        <button
          onClick={onRefresh}
          title="Check again"
          aria-label="Check again"
          className="flex shrink-0 items-center justify-center h-7 w-7 rounded-lg border border-slate-600 bg-slate-700/60 hover:bg-slate-600 text-slate-300 transition-colors"
        >
          <svg
            className="h-3.5 w-3.5"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M21 12a9 9 0 1 1-2.64-6.36" />
            <polyline points="21 3 21 9 15 9" />
          </svg>
        </button>
      </div>
    </div>
  )
}

function updateStateBody({
  updateState,
  appVersion,
  onUpdateNow,
  onUpdateRetry,
  onUpdateRefresh,
}: {
  updateState: UpdateState
  appVersion: string
  onUpdateNow: () => void
  onUpdateRetry: () => void
  onUpdateRefresh: () => void
}) {
  if (updateState.kind === 'disabled' || updateState.kind === 'error') {
    return <UpdateErrorCard updateState={updateState} appVersion={appVersion} onRetry={onUpdateRetry} />
  }
  if (updateState.kind === 'checking') return <UpdateCheckingButton />
  if (updateState.kind === 'available') {
    return <UpdateAvailableCard updateState={updateState} onUpdateNow={onUpdateNow} />
  }
  if (updateState.kind === 'updating') {
    return <UpdateProgressCard title="Updating the app…" detail={updateState.detail} />
  }
  if (updateState.kind === 'downloading') {
    return <UpdateDownloadingCard updateState={updateState} />
  }
  if (updateState.kind === 'downloaded') {
    return (
      <UpdateProgressCard
        title={`Installing update v${updateState.version}…`}
        detail={updateState.detail}
      />
    )
  }
  if (updateState.kind === 'not-available') {
    return (
      <UpdateNotAvailableCard
        updateState={updateState}
        appVersion={appVersion}
        onRefresh={onUpdateRefresh}
      />
    )
  }
  return (
    <button
      onClick={onUpdateNow}
      className="w-full py-2.5 rounded-lg border border-slate-600 bg-slate-700 hover:bg-slate-600 text-slate-200 text-sm font-medium transition-colors flex items-center justify-center gap-2"
    >
      <>↺  Update app</>
    </button>
  )
}

function UpdateSection({
  updateState,
  appVersion,
  lastCheckedAt,
  onUpdateNow,
  onUpdateRetry,
  onUpdateRefresh,
}: {
  updateState: UpdateState
  appVersion: string
  lastCheckedAt: string | null
  onUpdateNow: () => void
  onUpdateRetry: () => void
  onUpdateRefresh: () => void
}) {
  return (
    <div className="px-5 pt-4">
      {updateStateBody({ updateState, appVersion, onUpdateNow, onUpdateRetry, onUpdateRefresh })}
      {lastCheckedAt && (
        <p className="text-slate-500 text-[10px] text-center mt-1">
          Last checked: {new Date(lastCheckedAt).toLocaleString()}
        </p>
      )}
    </div>
  )
}

function UnpairSection({
  status,
  error,
  showConfirm,
  onDismiss,
  onUnpair,
  onResetError,
  onRequestConfirm,
  onCancelConfirm,
}: {
  status: UnpairStatus
  error: string
  showConfirm: boolean
  onDismiss: () => void
  onUnpair: () => void
  onResetError: () => void
  onRequestConfirm: () => void
  onCancelConfirm: () => void
}) {
  let content
  if (status === 'pending-revocation') {
    content = (
      <div className="flex flex-col gap-2 bg-amber-950 border border-amber-800 rounded-xl p-4">
        <p className="text-amber-300 text-xs font-medium text-center">
          !  Local reset — server revocation pending
        </p>
        <p className="text-amber-400 text-xs text-center">
          The server could not be reached. Local credentials were cleared but server revocation
          could not be confirmed.
        </p>
        <button
          onClick={onDismiss}
          className="w-full py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-xs font-bold transition-colors"
        >
          Continue to setup
        </button>
      </div>
    )
  } else if (status === 'disconnecting') {
    content = (
      <div className="flex flex-col gap-2 bg-slate-800 border border-slate-600 rounded-xl p-4">
        <p className="text-slate-200 text-xs font-medium text-center flex items-center justify-center gap-2">
          <span className="w-4 h-4 border-2 border-teal-400 border-t-transparent rounded-full animate-spin" />
          Disconnecting...
        </p>
        <p className="text-slate-400 text-xs text-center">
          Stopping telemetry and verifying with the Dashboard…
        </p>
      </div>
    )
  } else if (status === 'disconnected') {
    content = (
      <div className="flex flex-col gap-2 bg-emerald-950 border border-emerald-800 rounded-xl p-4">
        <p className="text-emerald-300 text-xs font-medium text-center">Disconnected</p>
        <p className="text-emerald-400 text-xs text-center">
          The Dashboard has confirmed the device is unpaired. Telemetry has been stopped and local
          credentials cleared.
        </p>
      </div>
    )
  } else if (status === 'error') {
    content = (
      <div className="flex flex-col gap-2 bg-red-950 border border-red-800 rounded-xl p-4">
        <p className="text-red-300 text-xs font-medium text-center">Unpair failed</p>
        <p className="text-red-400 text-xs text-center">{error}</p>
        <div className="flex gap-2">
          <button
            onClick={onResetError}
            className="flex-1 py-2 rounded-lg border border-slate-600 text-slate-400 text-xs font-medium hover:text-slate-200 transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={onUnpair}
            className="flex-1 py-2 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-bold transition-colors"
          >
            Retry
          </button>
        </div>
      </div>
    )
  } else if (!showConfirm) {
    content = (
      <button
        onClick={onRequestConfirm}
        className="w-full py-2.5 rounded-lg border border-red-800 bg-red-950 hover:bg-red-900 text-red-400 hover:text-red-300 text-sm font-medium transition-colors flex items-center justify-center gap-2 disabled:opacity-60"
      >
        Disconnect & Unpair Device
      </button>
    )
  } else {
    content = (
      <div className="flex flex-col gap-2 bg-red-950 border border-red-800 rounded-xl p-4">
        <p className="text-red-300 text-xs font-medium text-center">
          This will wipe your token and reset the app. Are you sure?
        </p>
        <div className="flex gap-2">
          <button
            onClick={onCancelConfirm}
            className="flex-1 py-2 rounded-lg border border-slate-600 text-slate-400 text-xs font-medium hover:text-slate-200 transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={onUnpair}
            className="flex-1 py-2 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-bold transition-colors"
          >
            Yes, Unpair
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="px-5 pt-3 pb-5">
      {content}
      <p className="text-center text-slate-600 text-xs mt-2">
        Verifies the disconnect with the Dashboard before clearing local credentials.
      </p>
    </div>
  )
}

export default function DeviceInfo() {
  const navigate = useNavigate()
  const { setIsProvisioned, setIsEmulatorRunning } = useApp()
  const [updateState, setUpdateState] = useState<UpdateState>({ kind: 'idle' })
  const [appVersion, setAppVersion] = useState('0.1.0')
  const appVersionRef = useRef('0.1.0')
  const [lastCheckedAt, setLastCheckedAt] = useState<string | null>(null)
  const [showConfirm, setShowConfirm] = useState(false)
  const [unpairStatus, setUnpairStatus] = useState<UnpairStatus>('idle')
  const [unpairError, setUnpairError] = useState('')
  const [dnaRows, setDnaRows] = useState<DnaRow[]>([])
  const [loginItemEnabled, setLoginItemEnabled] = useState(false)
  const [loginItemSupported, setLoginItemSupported] = useState(false)

  // Best-effort read of the macOS login item so the Launch Settings toggle
  // reflects the OS state (source of truth) rather than a local copy.
  useEffect(() => {
    let cancelled = false
    ;(async () => {
      if (!window.electronAPI) return
      try {
        const settings = await window.electronAPI.app.getLoginItemSettings()
        if (!cancelled) {
          setLoginItemEnabled(settings.enabled)
          setLoginItemSupported(settings.supported)
        }
      } catch {
        if (!cancelled) setLoginItemSupported(false)
      }
    })()
    return () => { cancelled = true }
  }, [])

  async function handleToggleLaunchAtLogin(enabled: boolean) {
    if (!window.electronAPI) return
    setLoginItemEnabled(enabled)
    try {
      const result = await window.electronAPI.app.setLoginItemSettings(enabled)
      setLoginItemEnabled(result.enabled && result.ok)
    } catch {
      setLoginItemEnabled(!enabled)
    }
  }

  useEffect(() => {
    async function loadDna() {
      const [deviceId, apiKey, deviceName, siteId, deviceType, deviceOs] = await Promise.all([
        credentialStorage.getDeviceId(),
        credentialStorage.getApiKey(),
        credentialStorage.getMetadata('device_name'),
        credentialStorage.getMetadata('site_id'),
        credentialStorage.getMetadata('device_type'),
        credentialStorage.getMetadata('device_os'),
      ])

      const localDna = window.electronAPI ? await window.electronAPI.device.dna() : null
      const detectedVersion = window.electronAPI ? await window.electronAPI.app.getVersion() : null
      if (detectedVersion) {
        appVersionRef.current = detectedVersion
        setAppVersion(detectedVersion)
      }

      const build = (backend: DeviceRecord | null) => {
        const version = `v${detectedVersion ?? appVersionRef.current}`
        setDnaRows(
          buildDnaRows({
            localDna,
            backend,
            deviceName,
            siteId,
            deviceType,
            deviceOs,
            version,
          }),
        )
      }

      // Phase 1: render immediately from a cached device record (or the local
      // fallbacks) so the page never shows an empty DNA template.
      build(deviceId ? getCachedDevice(deviceId) : null)

      // Phase 2: refresh from the backend and cache the result.
      if (deviceId && apiKey) {
        try {
          const backend = await fetchDevice(deviceId, apiKey)
          setCachedDevice(deviceId, backend)
          build(backend)
        } catch {
          // keep the cached/local rows
        }
      }
    }
    loadDna()
  }, [])

  async function startAndroidAppAction() {
    setUpdateState({ kind: 'checking' })
    try {
      const started = await startAndroidAppUpdate()
      if (!started) {
        setUpdateState((prev) =>
          prev.kind === 'checking'
            ? {
                kind: 'error',
                message: 'Update did not start',
              }
            : prev,
        )
      } else {
        setUpdateState((prev) =>
          prev.kind === 'checking'
            ? {
                kind: 'updating',
                detail: 'Downloading update; confirm installation when prompted',
              }
            : prev,
        )
      }
    } catch (err) {
      setUpdateState((prev) =>
        prev.kind === 'checking'
          ? {
              kind: 'error',
              message: err instanceof Error ? err.message : 'Update failed',
            }
          : prev,
      )
    }
  }

  async function checkAndroidUpdate() {
    setUpdateState({ kind: 'checking' })
    try {
      const result = await checkAndroidAppUpdate()
      if (!result) {
        setUpdateState({ kind: 'idle' })
        return
      }
      if (result.currentVersion) {
        const currentVersion = result.currentVersion
        appVersionRef.current = currentVersion
        setAppVersion(currentVersion)
        setDnaRows((rows) =>
          rows.map((row) =>
            row.label === 'Agent Ver' ? { ...row, value: `v${currentVersion}` } : row,
          ),
        )
      }
      setUpdateState(androidUpdateStateFromCheck(result))
      setLastCheckedAt(new Date().toISOString())
    } catch (err) {
      setUpdateState({
        kind: 'error',
        message: err instanceof Error ? err.message : 'Update check failed',
      })
    }
  }

  async function handleUpdateRefresh() {
    if (isAndroidNativeAgentAvailable()) {
      await checkAndroidUpdate()
      return
    }
    await handleUpdateNow()
  }

  async function handleUpdateRetry() {
    if (isAndroidNativeAgentAvailable()) {
      await checkAndroidUpdate()
      return
    }
    await handleUpdateNow()
  }

  async function handleUpdateNow() {
    if (isAndroidNativeAgentAvailable()) {
      await startAndroidAppAction()
      return
    }
    if (!window.electronAPI) {
      setUpdateState({ kind: 'disabled', reason: 'No update service is available in this context' })
      return
    }
    const result = await window.electronAPI.app.updateNow()
    if (result.status === 'disabled') setUpdateState({ kind: 'disabled', reason: result.message })
    else if (result.status === 'error') setUpdateState({ kind: 'error', message: result.message ?? 'Update failed' })
    // Authoritative progress (checking/downloading/installing) and the terminal
    // "not-available" state arrive via app:update:status events from the main
    // process; this call just arms and starts the one-shot.
  }

  useEffect(() => {
    let cancelled = false
    let handle: { remove: () => Promise<void> } | null = null
    void addAndroidAgentListener('appUpdateStatus', (data) => {
      if (cancelled) return
      const envelope = data as {
        payload?: { status?: string; version?: string; message?: string }
        status?: string
        version?: string
        message?: string
      }
      const payload = envelope.payload ?? envelope
      const nextState = androidUpdateStateFromEvent(payload)
      if (nextState) setUpdateState(nextState)
    })
      .then((listener) => {
        if (!listener) return
        if (cancelled) void listener.remove()
        else handle = listener
      })
      .catch(() => {
        // Native update status listener is best-effort.
      })
    return () => {
      cancelled = true
      if (handle) void handle.remove()
    }
  }, [])

  useEffect(() => {
    if (!isAndroidNativeAgentAvailable()) return
    void checkAndroidUpdate()
    // Match desktop Settings: check once on open so the card starts from the
    // real feed state instead of an unverified idle button.
  }, [])

  // Subscribe to authoritative update-status events pushed from the main
  // process (electron-updater lifecycle), and seed with the current state.
  useEffect(() => {
    let unsubscribe: (() => void) | undefined
    let cancelled = false
    async function refreshUpdateState() {
      if (cancelled) return
      const current = await window.electronAPI?.app?.getUpdateState?.()
      if (!current || cancelled || isUpdateInProgress(current.state.kind)) return
      void window.electronAPI?.app?.checkForUpdates?.()
    }
    async function setup() {
      if (!window.electronAPI) return
      try {
        unsubscribe = window.electronAPI.updates?.onStatus((payload) => {
          const p = payload as UpdateStatePayload
          const next = p.state
          if (!cancelled) {
            setUpdateState(next)
            if (p.lastCheckedAt) setLastCheckedAt(p.lastCheckedAt)
          }
        })
        const seed = await window.electronAPI.app?.getUpdateState?.()
        if (seed && !cancelled) {
          setUpdateState(seed.state)
          if (seed.lastCheckedAt) setLastCheckedAt(seed.lastCheckedAt)
        }
        if (!cancelled && shouldCheckDesktopUpdate(seed)) {
          void window.electronAPI.app?.checkForUpdates?.()
        }
      } catch {
        // Best-effort: without an update backend the view just shows the idle
        // "Check for Updates" state.
      }
    }
    setup()
    // While Settings is open, refresh once a minute so a release published in
    // the background appears without the operator leaving the page. The main
    // process still coalesces overlapping checks.
    const interval = window.setInterval(() => {
      void refreshUpdateState()
    }, 60_000)
    // The main process also checks shortly after launch, every 10 minutes, on
    // window focus, and when the machine wakes; state is pushed here via
    // app:update:status events.
    return () => {
      cancelled = true
      unsubscribe?.()
      window.clearInterval(interval)
    }
  }, [])

  async function stopDeviceProcesses() {
    // Stop the emulator/agent child processes so telemetry stops and the
    // device stays unpaired (no orphaned process re-sends/re-provisions).
    try {
      await window.electronAPI?.emulator?.stop()
    } catch {
      /* best-effort */
    }
    try {
      await window.electronAPI?.agent?.stop()
    } catch {
      /* best-effort */
    }
    if (isAndroidNativeAgentAvailable()) {
      await stopAndroidAgent()
    }
  }

  async function handleUnpair() {
    setUnpairStatus('disconnecting')
    setUnpairError('')
    setShowConfirm(false)
    void recordAndroidAppEvent('info', 'unpair', 'Disconnect and unpair requested')
    try {
      const deviceId = await credentialStorage.getDeviceId()
      const apiKey = await credentialStorage.getApiKey()

      // Mock/absent device: local-only reset — nothing to coordinate with the server.
      if (!deviceId || deviceId.startsWith('mock-token-')) {
        await completeLocalTeardown()
        navigate('/setup')
        return
      }

      try {
        await performUnpair(deviceId, apiKey ?? '', stopDeviceProcesses)
        clearCachedTelemetry(deviceId)
        await completeLocalTeardown()
        setUnpairStatus('disconnected')
        window.setTimeout(() => navigate('/setup'), 1800)
      } catch (err) {
        const outcome = await resolveUnpairFailure(err, deviceId, completeLocalTeardown)
        if (outcome.status === 'error') {
          setUnpairError(outcome.error ?? 'Unpair failed')
          setUnpairStatus('error')
        } else {
          setUnpairStatus(outcome.status)
          if (outcome.status === 'disconnected') {
            window.setTimeout(() => navigate('/setup'), 1800)
          }
        }
      }
    } catch (err) {
      setUnpairError(err instanceof Error ? err.message : 'Unable to complete local reset')
      setUnpairStatus('error')
    }
  }

  /** Local teardown shared by every completion path: stop processes, wipe the
   *  emulator stash (so the device isn't re-adopted on next launch), clear the
   *  credentials file and reset provisioning state. */
  async function completeLocalTeardown() {
    await stopDeviceProcesses()
    try {
      await window.electronAPI?.emulator?.cleanup()
    } catch {
      /* best-effort */
    }
    try {
      await window.electronAPI?.agent?.cleanup()
    } catch {
      /* best-effort */
    }
    if (isAndroidNativeAgentAvailable()) {
      await cleanupAndroidAgent()
    }
    await credentialStorage.clear()
    setIsEmulatorRunning(false)
    setIsProvisioned(false)
  }

  function handleDismissPendingRevocation() {
    navigate('/setup')
  }

  const handleCancelUnpairError = () => {
    setUnpairStatus('idle')
    setUnpairError('')
  }

  return (
    <AppFrame subtitle="Device Info & Settings" icon="settings">
      <div className="flex-1 overflow-y-auto min-h-0 logs-scroll">
        <DeviceDnaSection rows={dnaRows} />
        <LaunchSettingsSection
          supported={loginItemSupported}
          enabled={loginItemEnabled}
          onToggle={handleToggleLaunchAtLogin}
        />
        <UpdateSection
          updateState={updateState}
          appVersion={appVersion}
          lastCheckedAt={lastCheckedAt}
          onUpdateNow={handleUpdateNow}
          onUpdateRetry={handleUpdateRetry}
          onUpdateRefresh={handleUpdateRefresh}
        />
        <UnpairSection
          status={unpairStatus}
          error={unpairError}
          showConfirm={showConfirm}
          onDismiss={handleDismissPendingRevocation}
          onUnpair={handleUnpair}
          onResetError={handleCancelUnpairError}
          onRequestConfirm={() => setShowConfirm(true)}
          onCancelConfirm={() => setShowConfirm(false)}
        />
      </div>
    </AppFrame>
  )
}
