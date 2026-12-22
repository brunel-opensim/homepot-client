import { useState, useEffect, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import TabBar from '../components/TabBar'
import Icon from '../components/Icon'
import { useApp } from '../context/AppContext'
import { credentialStorage } from '../services/credentialStorage'
import { fetchDevice, unpairDevice, ApiError } from '../services/api'
import { clearCachedTelemetry, getCachedDevice, setCachedDevice } from '../services/telemetryCache'
import type { DeviceRecord } from '../services/api'
import type { UpdateState, UpdateStatePayload } from '../services/credentialStorage'
import { formatDeviceType } from '../utils/deviceIdentity'
import { OFFLINE_CHECK_INTERVAL_MS, OFFLINE_CHECK_TIMEOUT_MS } from '../config/polling'
import {
  addAndroidAgentListener,
  cleanupAndroidAgent,
  getAndroidAgentStatus,
  isAndroidNativeAgentAvailable,
  startAndroidAppRollback,
  startAndroidAppUpdate,
  stopAndroidAgent,
} from '../services/androidAgent'
import type { AndroidAgentStatus } from '../services/homepotAgentPlugin'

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

export default function DeviceInfo() {
  const navigate = useNavigate()
  const { setIsProvisioned, setIsEmulatorRunning } = useApp()
  const [updateState, setUpdateState] = useState<UpdateState>({ kind: 'idle' })
  // Native Android runtime status is only read once here to decide whether
  // the debuggable-build rollback action is available; runtime details are
  // shown on the Dashboard instead of an in-app Agent Runtime card.
  const [androidStatus, setAndroidStatus] = useState<AndroidAgentStatus | null>(null)
  const lastAndroidActionRef = useRef<'update' | 'rollback' | null>(null)
  const [appVersion, setAppVersion] = useState('0.1.0')
  const [lastCheckedAt, setLastCheckedAt] = useState<string | null>(null)
  const [showConfirm, setShowConfirm] = useState(false)
  const [unpairStatus, setUnpairStatus] = useState<'idle' | 'disconnecting' | 'disconnected' | 'pending-revocation' | 'error'>('idle')
  const [unpairError, setUnpairError] = useState('')
  const [dnaRows, setDnaRows] = useState<DnaRow[]>([])
  const [loginItemEnabled, setLoginItemEnabled] = useState(false)
  const [loginItemSupported, setLoginItemSupported] = useState(false)

  useEffect(() => {
    if (!isAndroidNativeAgentAvailable()) return
    let cancelled = false
    Promise.resolve(getAndroidAgentStatus())
      .then((status) => {
        if (!cancelled) setAndroidStatus(status)
      })
      .catch(() => {
        // Status is best-effort; the rollback action stays hidden on failure.
      })
    return () => {
      cancelled = true
    }
  }, [])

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
      if (detectedVersion) setAppVersion(detectedVersion)

      const build = (backend: DeviceRecord | null) => {
        let hostname: string
        let mac: string
        let ip: string
        let os: string
        let version = 'v0.1.0'
        let lifecycle: string | null = null

        if (localDna) {
          hostname = localDna.hostname
          mac = backend?.mac_address || localDna.mac
          ip = backend?.local_ip || localDna.ip
          os = backend?.os_details ? formatOs(backend.os_details) : formatOs(localDna.platform)
          version = `v${detectedVersion ?? '0.1.0'}`
        } else {
          hostname = backend?.name || deviceName || 'My-Device'
          mac = backend?.mac_address || '—'
          ip = backend?.local_ip || '—'
          os = backend?.os_details ? formatOs(backend.os_details) : (deviceOs ? formatOs(deviceOs) : 'Web')
        }

        if (backend?.lifecycle_state) {
          lifecycle = backend.lifecycle_state.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())
        }

        const rows: DnaRow[] = [
          { label: 'Hostname', value: hostname },
          { label: 'Site ID', value: backend?.site_id || siteId || '—' },
          { label: 'Device Type', value: backend?.device_type ? formatDeviceType(backend.device_type) : (deviceType ? formatDeviceType(deviceType) : 'POS Terminal') },
          { label: 'MAC Addr', value: mac },
          { label: 'Local IP', value: ip },
          { label: 'OS', value: os },
        ]
        if (lifecycle) {
          rows.push({ label: 'Lifecycle', value: lifecycle })
        }
        rows.push({ label: 'Agent Ver', value: version })

        setDnaRows(rows)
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

  async function startAndroidAppAction(rollback: boolean) {
    lastAndroidActionRef.current = rollback ? 'rollback' : 'update'
    setUpdateState({ kind: 'checking' })
    try {
      const started = rollback ? await startAndroidAppRollback() : await startAndroidAppUpdate()
      if (!started) {
        setUpdateState((prev) =>
          prev.kind === 'checking'
            ? {
                kind: 'error',
                message: rollback ? 'Rollback did not start' : 'Update did not start',
              }
            : prev,
        )
      } else {
        setUpdateState((prev) =>
          prev.kind === 'checking'
            ? {
                kind: 'updating',
                detail: rollback
                  ? 'Downloading previous version; confirm installation when prompted'
                  : 'Downloading update; confirm installation when prompted',
              }
            : prev,
        )
      }
    } catch (err) {
      setUpdateState((prev) =>
        prev.kind === 'checking'
          ? {
              kind: 'error',
              message: err instanceof Error ? err.message : rollback ? 'Rollback failed' : 'Update failed',
            }
          : prev,
      )
    }
  }

  async function handleRollbackNow() {
    if (!isAndroidNativeAgentAvailable()) return
    await startAndroidAppAction(true)
  }

  async function handleUpdateRetry() {
    if (
      isAndroidNativeAgentAvailable() &&
      lastAndroidActionRef.current === 'rollback'
    ) {
      await handleRollbackNow()
      return
    }
    await handleUpdateNow()
  }

  async function handleUpdateNow() {
    if (isAndroidNativeAgentAvailable()) {
      await startAndroidAppAction(false)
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
      if (payload.status === 'downloading') {
        setUpdateState({ kind: 'downloading', percent: 0 })
      } else if (
        payload.status === 'installing' ||
        payload.status === 'awaiting_confirmation'
      ) {
        setUpdateState({
          kind: 'updating',
          detail: payload.message || 'Confirm installation when prompted',
        })
      } else if (payload.status === 'error') {
        setUpdateState({
          kind: 'error',
          message:
            payload.message ||
            (lastAndroidActionRef.current === 'rollback'
              ? 'Rollback failed'
              : 'Update failed'),
        })
      } else if (payload.status === 'installed') {
        setUpdateState({
          kind: 'not-available',
          detail: payload.message || `Installed ${payload.version ?? ''}`.trim(),
        })
      }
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

  // Subscribe to authoritative update-status events pushed from the main
  // process (electron-updater lifecycle), and seed with the current state.
  useEffect(() => {
    let unsubscribe: (() => void) | undefined
    let cancelled = false
    async function refreshUpdateState() {
      if (cancelled) return
      const current = await window.electronAPI?.app?.getUpdateState?.()
      if (!current || cancelled) return
      // Never re-check while a check, download, or install is already running.
      if (['checking', 'downloading', 'downloaded', 'updating'].includes(current.state.kind)) return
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
        // Opening Settings is an explicit request for fresh state, so do not
        // wait for the background poll. The main process coalesces checks and
        // the seed timestamp throttles repeat mounts, so this stays cheap.
        const active = seed && ['checking', 'downloading', 'downloaded', 'updating'].includes(seed.state.kind)
        const last = seed?.lastCheckedAt ? Date.parse(seed.lastCheckedAt) : 0
        if (!cancelled && !active && (!Number.isFinite(last) || Date.now() - last >= 60_000)) {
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
        // Detect whether the boot-time service owns the agent. In that mode the
        // agent cannot be stopped from the app (it is a SYSTEM service) and it
        // will not go offline until the server revokes credentials, so the
        // disconnect/offline steps below are skipped to keep unpair responsive.
        let serviceMode = false
        try {
          const status = await window.electronAPI?.agent?.status() as { mode?: string } | undefined
          serviceMode = status?.mode === 'service'
        } catch {
          /* fall back to the child-process flow */
        }

        if (!serviceMode) {
          // 1) Disconnect: stop the emulator/agent so telemetry stops. The agent
          //    posts a final OFFLINE heartbeat on graceful shutdown.
          await stopDeviceProcesses()

          // 2) Check: ask the Dashboard whether the device is now OFFLINE.
          //    Best-effort and bounded — unpair below re-confirms the server-side
          //    state authoritatively, so a timeout here still proceeds.
          await waitForOffline(deviceId, apiKey ?? '')
        }

        // 3) Unpair: the server revokes credentials, marks the device unpaired and
        //    returns an acknowledgement describing the confirmed end state.
        const ack = await unpairDevice(deviceId, apiKey ?? '', {
          reason: 'User-initiated unpair from device settings',
          idempotencyKey: `unpair-${deviceId}`,
        })

        // 4) Acknowledge: only show "Disconnected" once the Dashboard has
        //    confirmed the lifecycle is unpaired.
        if (!ack.confirmed) {
          throw new ApiError(
            'The Dashboard could not confirm the disconnect. Please retry.',
            202,
          )
        }

        clearCachedTelemetry(deviceId)
        await completeLocalTeardown()
        setUnpairStatus('disconnected')
        window.setTimeout(() => navigate('/setup'), 1800)
      } catch (err) {
        if (isAlreadyUnpairedError(err)) {
          // The Dashboard already holds this device as unpaired (for example,
          // an earlier unpair transitioned on the server but its response was
          // lost). Finish the local disconnect instead of showing an error.
          clearCachedTelemetry(deviceId)
          await completeLocalTeardown()
          setUnpairStatus('disconnected')
          window.setTimeout(() => navigate('/setup'), 1800)
        } else if (err instanceof ApiError && err.status >= 500) {
          // The server failed before confirming the transition. Clear local
          // credentials so the device is not stuck; report revocation pending.
          clearCachedTelemetry(deviceId)
          await completeLocalTeardown()
          setUnpairStatus('pending-revocation')
        } else if (err instanceof ApiError) {
          setUnpairError(err.message)
          setUnpairStatus('error')
        } else {
          // Network failure — perform local-only reset
          clearCachedTelemetry(deviceId)
          await completeLocalTeardown()
          setUnpairStatus('pending-revocation')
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

  return (
    <div className="h-screen bg-slate-900 flex items-center justify-center p-4 font-sans overflow-hidden">
      <div className="w-full max-w-sm h-full bg-slate-800 rounded-2xl shadow-2xl border border-slate-700 flex flex-col overflow-hidden">

        {/* Header */}
        <div className="flex items-center justify-between px-5 pt-5 pb-3 border-b border-slate-700 shrink-0">
          <div>
            <h1 className="text-slate-100 font-bold text-base tracking-wide">HOMEPOT Agent</h1>
            <p className="text-slate-500 text-xs">Device Info & Settings</p>
          </div>
          <div className="w-8 h-8 rounded-full bg-slate-700 border border-slate-600 flex items-center justify-center">
            <span className="text-base"><Icon name="settings" /></span>
          </div>
        </div>

        {/* Scrollable content */}
        <div className="flex-1 overflow-y-auto min-h-0 logs-scroll">
        {/* Device DNA */}
        <div className="px-5 pt-4">
          <p className="text-slate-500 text-xs font-medium uppercase tracking-widest mb-2">Device DNA</p>
          <div className="bg-slate-700 rounded-xl overflow-hidden border border-slate-600">
            {dnaRows.map((row, index) => (
              <div
                key={row.label}
                className={`flex items-center justify-between px-4 py-2.5 ${
                  index < dnaRows.length - 1 ? 'border-b border-slate-600' : ''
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

        {/* Launch Settings */}
        {loginItemSupported && (
          <div className="px-5 pt-4">
            <p className="text-slate-500 text-xs font-medium uppercase tracking-widest mb-2">Launch Settings</p>
            <div className="bg-slate-700 rounded-xl border border-slate-600 p-4 flex items-center justify-between gap-3">
              <div className="flex-1">
                <p className="text-slate-200 text-xs font-medium">Start at login</p>
                <p className="text-slate-400 text-xs mt-0.5">
                  {loginItemEnabled
                    ? 'The agent resumes automatically after this device restarts'
                    : 'Opened manually — a reboot leaves the device offline until launched'}
                </p>
              </div>
              <button
                type="button"
                role="switch"
                aria-label="Start at login"
                aria-checked={loginItemEnabled}
                onClick={() => handleToggleLaunchAtLogin(!loginItemEnabled)}
                className={`relative w-12 h-6 rounded-full p-1 transition-colors shrink-0 ${
                  loginItemEnabled ? 'bg-teal-600' : 'bg-slate-500'
                }`}
              >
                <span
                  className={`block w-4 h-4 rounded-full bg-white transition-transform ${
                    loginItemEnabled ? 'translate-x-6' : 'translate-x-0'
                  }`}
                />
              </button>
            </div>
          </div>
        )}

        {/* App Update */}
        <div className="px-5 pt-4">
          {updateState.kind === 'disabled' || updateState.kind === 'error' ? (
            <div className={`flex flex-col gap-2 rounded-xl p-3 ${updateState.kind === 'error' ? 'bg-red-950 border border-red-800' : 'bg-slate-800 border border-slate-600'}`}>
              <p className={`text-xs font-medium text-center ${updateState.kind === 'error' ? 'text-red-300' : 'text-slate-300'}`}>
                {updateState.kind === 'error' ? 'Update check failed' : 'Automatic updates are not enabled for this build'}
              </p>
              {(updateState.kind === 'error' ? updateState.message : updateState.reason) && (
                <p className={`text-xs text-center break-words ${updateState.kind === 'error' ? 'text-red-400' : 'text-slate-400'}`}>
                  {updateState.kind === 'error' ? updateState.message : updateState.reason}
                </p>
              )}
              <p className="text-slate-400 text-xs text-center">Current version {appVersion ? `v${appVersion}` : 'unknown'}</p>
              <button
                onClick={handleUpdateRetry}
                className="w-full py-2 rounded-lg border border-slate-600 bg-slate-700 hover:bg-slate-600 text-slate-200 text-xs font-medium transition-colors"
              >
                Retry
              </button>
            </div>
          ) : updateState.kind === 'checking' ? (
            <button
              disabled
              className="w-full py-2.5 rounded-lg border border-slate-600 bg-slate-700 text-slate-200 text-sm font-medium flex items-center justify-center gap-2 disabled:opacity-60"
            >
              <span className="w-4 h-4 border-2 border-slate-400 border-t-transparent rounded-full animate-spin" />
              Checking for updates…
            </button>
          ) : updateState.kind === 'available' ? (
            <div className="flex flex-col gap-2 bg-teal-950 border border-teal-800 rounded-xl p-3">
              <p className="text-teal-300 text-xs font-medium text-center">
                Update v{updateState.version} available
              </p>
              {updateState.detail && (
                <p className="text-teal-400 text-xs text-center break-words">{updateState.detail}</p>
              )}
              <button
                onClick={handleUpdateNow}
                className="w-full py-2 rounded-lg bg-teal-600 hover:bg-teal-500 text-white text-xs font-bold transition-colors"
              >
                {updateState.channel === 'source' ? 'Update app from source' : 'Update app'}
              </button>
            </div>
          ) : updateState.kind === 'updating' ? (
            <div className="flex flex-col gap-2 bg-teal-950 border border-teal-800 rounded-xl p-3">
              <p className="text-teal-300 text-xs font-medium text-center flex items-center justify-center gap-2">
                <span className="w-4 h-4 border-2 border-teal-300 border-t-transparent rounded-full animate-spin" />
                Updating the app…
              </p>
              {updateState.detail && (
                <p className="text-teal-400 text-xs text-center break-words">{updateState.detail}</p>
              )}
            </div>
          ) : updateState.kind === 'downloading' ? (
            <div className="flex flex-col gap-2 bg-teal-950 border border-teal-800 rounded-xl p-4">
              <p className="text-teal-300 text-xs font-medium text-center">
                Downloading… {updateState.percent}%
              </p>
              <div className="w-full h-1.5 rounded-full bg-teal-900 overflow-hidden">
                <div className="h-full bg-teal-500 transition-all" style={{ width: `${updateState.percent}%` }} />
              </div>
            </div>
          ) : updateState.kind === 'downloaded' ? (
            <div className="flex flex-col gap-2 bg-teal-950 border border-teal-800 rounded-xl p-3">
              <p className="text-teal-300 text-xs font-medium text-center flex items-center justify-center gap-2">
                <span className="w-4 h-4 border-2 border-teal-300 border-t-transparent rounded-full animate-spin" />
                Installing update v{updateState.version}…
              </p>
              {updateState.detail && (
                <p className="text-teal-400 text-xs text-center break-words">{updateState.detail}</p>
              )}
            </div>
          ) : updateState.kind === 'not-available' ? (
            <div className="flex flex-col gap-2">
              {updateState.detail && (
                <p className="text-slate-400 text-xs text-center break-words">{updateState.detail}</p>
              )}
              <div className="flex items-center justify-between gap-3 rounded-xl border border-emerald-800/60 bg-emerald-950/40 p-3">
                <div className="flex items-center gap-2">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-500/20">
                    <svg className="h-3 w-3 text-emerald-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <polyline points="20 6 9 17 4 12" />
                    </svg>
                  </span>
                  <p className="text-emerald-300 text-xs font-medium leading-tight">
                    Up to date
                    <span className="text-slate-400 font-normal ml-1.5">· v{appVersion}</span>
                  </p>
                </div>
                <button
                  onClick={handleUpdateNow}
                  title="Check again"
                  aria-label="Check again"
                  className="flex shrink-0 items-center justify-center h-7 w-7 rounded-lg border border-slate-600 bg-slate-700/60 hover:bg-slate-600 text-slate-300 transition-colors"
                >
                  <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="M21 12a9 9 0 1 1-2.64-6.36" />
                    <polyline points="21 3 21 9 15 9" />
                  </svg>
                </button>
              </div>
            </div>
          ) : (
            <button
              onClick={handleUpdateNow}
              className="w-full py-2.5 rounded-lg border border-slate-600 bg-slate-700 hover:bg-slate-600 text-slate-200 text-sm font-medium transition-colors flex items-center justify-center gap-2"
            >
              <>↺  Update app</>
            </button>
          )}
          {isAndroidNativeAgentAvailable() &&
            androidStatus?.rollbackSupported === true &&
            !['checking', 'downloading', 'downloaded', 'updating'].includes(updateState.kind) && (
              <div className="mt-2 flex flex-col gap-2 rounded-xl border border-amber-800/60 bg-amber-950/30 p-3">
                <p className="text-amber-200 text-xs text-center">
                  Install the previous release from the rollback feed. Available on debuggable builds.
                </p>
                <button
                  type="button"
                  onClick={() => void handleRollbackNow()}
                  className="w-full py-2 rounded-lg border border-amber-700 bg-amber-900/40 hover:bg-amber-900/60 text-amber-200 text-xs font-medium transition-colors"
                >
                  Roll back app
                </button>
              </div>
            )}
          {lastCheckedAt && (
            <p className="text-slate-500 text-[10px] text-center mt-1">
              Last checked: {new Date(lastCheckedAt).toLocaleString()}
            </p>
          )}
        </div>

        {/* Disconnect & Unpair */}
        <div className="px-5 pt-3 pb-5">
          {unpairStatus === 'pending-revocation' ? (
            <div className="flex flex-col gap-2 bg-amber-950 border border-amber-800 rounded-xl p-4">
              <p className="text-amber-300 text-xs font-medium text-center">
                !  Local reset — server revocation pending
              </p>
              <p className="text-amber-400 text-xs text-center">
                The server could not be reached. Local credentials were cleared
                but server revocation could not be confirmed.
              </p>
              <button
                onClick={handleDismissPendingRevocation}
                className="w-full py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-xs font-bold transition-colors"
              >
                Continue to setup
              </button>
            </div>
          ) : unpairStatus === 'disconnecting' ? (
            <div className="flex flex-col gap-2 bg-slate-800 border border-slate-600 rounded-xl p-4">
              <p className="text-slate-200 text-xs font-medium text-center flex items-center justify-center gap-2">
                <span className="w-4 h-4 border-2 border-teal-400 border-t-transparent rounded-full animate-spin" />
                Disconnecting...
              </p>
              <p className="text-slate-400 text-xs text-center">
                Stopping telemetry and verifying with the Dashboard…
              </p>
            </div>
          ) : unpairStatus === 'disconnected' ? (
            <div className="flex flex-col gap-2 bg-emerald-950 border border-emerald-800 rounded-xl p-4">
              <p className="text-emerald-300 text-xs font-medium text-center">
                Disconnected
              </p>
              <p className="text-emerald-400 text-xs text-center">
                The Dashboard has confirmed the device is unpaired. Telemetry has
                been stopped and local credentials cleared.
              </p>
            </div>
          ) : unpairStatus === 'error' ? (
            <div className="flex flex-col gap-2 bg-red-950 border border-red-800 rounded-xl p-4">
              <p className="text-red-300 text-xs font-medium text-center">
                Unpair failed
              </p>
              <p className="text-red-400 text-xs text-center">{unpairError}</p>
              <div className="flex gap-2">
                <button
                  onClick={() => { setUnpairStatus('idle'); setUnpairError('') }}
                  className="flex-1 py-2 rounded-lg border border-slate-600 text-slate-400 text-xs font-medium hover:text-slate-200 transition-colors"
                >
                  Cancel
                </button>
                <button
                  onClick={handleUnpair}
                  className="flex-1 py-2 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-bold transition-colors"
                >
                  Retry
                </button>
              </div>
            </div>
          ) : !showConfirm ? (
            <button
              onClick={() => setShowConfirm(true)}
              className="w-full py-2.5 rounded-lg border border-red-800 bg-red-950 hover:bg-red-900 text-red-400 hover:text-red-300 text-sm font-medium transition-colors flex items-center justify-center gap-2 disabled:opacity-60"
            >
              Disconnect & Unpair Device
            </button>
          ) : (
            <div className="flex flex-col gap-2 bg-red-950 border border-red-800 rounded-xl p-4">
              <p className="text-red-300 text-xs font-medium text-center">
                This will wipe your token and reset the app. Are you sure?
              </p>
              <div className="flex gap-2">
                <button
                  onClick={() => setShowConfirm(false)}
                  className="flex-1 py-2 rounded-lg border border-slate-600 text-slate-400 text-xs font-medium hover:text-slate-200 transition-colors"
                >
                  Cancel
                </button>
                <button
                  onClick={handleUnpair}
                  className="flex-1 py-2 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-bold transition-colors"
                >
                  Yes, Unpair
                </button>
              </div>
            </div>
          )}
          <p className="text-center text-slate-600 text-xs mt-2">
            Verifies the disconnect with the Dashboard before clearing local
            credentials.
          </p>
        </div>

        </div>

        {/* Tab Bar */}
        <TabBar />
      </div>
    </div>
  )
}
