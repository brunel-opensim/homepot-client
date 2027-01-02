import { Fragment, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useLocation } from 'react-router-dom'
import { useApp, type SetupState } from '../context/AppContext'
import { backendBaseUrl } from '../config/api'
import { credentialStorage } from '../services/credentialStorage'
import { bootstrapProvision, checkDeviceName, verifyBootstrapCredentials } from '../services/api'
import useDeviceCatalog from '../hooks/useDeviceCatalog'
import { browserOSDetails, isAndroidAppShell } from '../utils/deviceOsDetection'
import { osFamilyFromDetails } from '../utils/deviceOsFamily'
import { nativeOSDetails } from '../utils/deviceOsVersion'
import { formatDeviceType } from '../utils/deviceType'
import { isAndroidNativeAgentAvailable } from '../services/androidAgentAvailability'
import { recordAndroidAppEvent } from '../services/androidAgentEvents'
import { getAndroidAgentStatus, startAndroidAgent } from '../services/androidAgentLifecycle'
import { rolesForFamily, roleToLegacyType } from '../utils/deviceTaxonomy'

const EMULATOR_TYPES: { value: string; label: string; deviceType: string; os: string; mockMac: string; description: string }[] = [
  { value: 'linux_pos', label: 'Linux POS', deviceType: 'pos_terminal', os: 'Linux 6.8.0 (Debian 12)', mockMac: '02:42:ac:11:00:02', description: 'Simulates a Linux-based POS terminal' },
  { value: 'android_pos', label: 'Android POS', deviceType: 'pos_terminal', os: 'Android 14', mockMac: '02:42:ac:11:00:03', description: 'Simulates an Android POS tablet' },
  { value: 'windows_pos', label: 'Windows POS', deviceType: 'pos_terminal', os: 'Windows 11', mockMac: '02:42:ac:11:00:04', description: 'Simulates a Windows-based POS terminal' },
  { value: 'macos_pos', label: 'macOS POS', deviceType: 'pos_terminal', os: 'macOS 14', mockMac: '02:42:ac:11:00:05', description: 'Simulates a macOS POS terminal' },
  { value: 'ios_pos', label: 'iOS Tablet', deviceType: 'tablet', os: 'iOS 17', mockMac: '02:42:ac:11:00:06', description: 'Simulates an iOS POS tablet (network monitoring only)' },
]

async function detectOS(): Promise<string> {
  if (isAndroidNativeAgentAvailable()) {
    try {
      // Browser/WebView user agents freeze the Android version at "Android 10"
      // for fingerprinting resistance; the native status reports Build.VERSION.RELEASE.
      const status = await getAndroidAgentStatus()
      const detected = status?.osDetails?.trim()
      if (detected && /^Android\b/i.test(detected)) return detected
    } catch {
      // Fall through to Electron/browser detection if the native status probe fails.
    }
  }
  try {
    const dna = await window.electronAPI?.device.dna()
    if (dna?.platform) {
      const detected = nativeOSDetails(dna.platform, dna.release || '', dna.productVersion)
      if (detected) return detected
    }
  } catch {
    // Fall back to browser detection if the native bridge is unavailable.
  }
  return browserOSDetails()
}

interface ThemeSelectOption {
  value: string
  label: string
}

function ThemeSelect({
  id,
  label,
  value,
  options,
  onChange,
  required = false,
  hint,
}: {
  id: string
  label: string
  value: string
  options: ThemeSelectOption[]
  onChange: (value: string) => void
  required?: boolean
  hint?: string
}) {
  const [open, setOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)
  const selected = options.find((option) => option.value === value) ?? options[0]

  useEffect(() => {
    if (!open) return
    const handlePointerDown = (event: PointerEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('pointerdown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [open])

  return (
    <div className="flex flex-col gap-1">
      <label id={`${id}-label`} htmlFor={id} className="text-slate-300 text-sm font-medium">
        {label} {required && <span className="text-red-400">*</span>}
      </label>
      <div ref={containerRef} className="relative">
        <button
          id={id}
          type="button"
          aria-haspopup="listbox"
          aria-labelledby={`${id}-label ${id}-value`}
          aria-expanded={open}
          onClick={() => setOpen((current) => !current)}
          className="w-full px-3 py-2.5 rounded-lg bg-slate-700 border border-slate-600 text-slate-100 text-sm text-left flex items-center justify-between gap-2 focus:outline-none focus:border-emerald-500 transition-colors"
        >
          <span id={`${id}-value`} className={selected?.value === '' ? 'text-slate-400' : ''}>
            {selected?.label ?? '-'}
          </span>
          <svg
            className={`h-4 w-4 shrink-0 text-slate-400 transition-transform ${open ? 'rotate-180' : ''}`}
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <polyline points="6 9 12 15 18 9" />
          </svg>
        </button>
        {open && (
          <div
            role="listbox"
            aria-labelledby={`${id}-label`}
            className="absolute z-30 mt-1 w-full max-h-56 overflow-y-auto rounded-lg border border-slate-600 bg-slate-800 p-1 shadow-2xl logs-scroll"
          >
            {options.map((option) => {
              const isSelected = option.value === value
              return (
                <button
                  key={option.value || 'empty'}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => {
                    onChange(option.value)
                    setOpen(false)
                  }}
                  className={`w-full rounded-md px-3 py-2 text-left text-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 ${
                    isSelected
                      ? 'bg-emerald-950/60 text-emerald-300'
                      : 'text-slate-200 hover:bg-slate-700'
                  }`}
                >
                  {option.label}
                </button>
              )
            })}
          </div>
        )}
      </div>
      {hint && <p className="text-slate-500 text-xs">{hint}</p>}
    </div>
  )
}

type SetupStep = { label: string; path?: string }

function StepIndicator({ current, steps }: { current: number; steps: SetupStep[] }) {
  return (
    <nav aria-label="Setup progress" className="flex items-start justify-center gap-1 w-full min-w-0">
      {steps.map((step, i) => {
        const content = (
          <>
            <div className={`w-7 h-7 shrink-0 rounded-full flex items-center justify-center text-xs font-bold border-2 transition-colors ${
              i < current
                ? 'bg-emerald-500 border-emerald-500 text-white'
                : i === current
                ? 'border-emerald-500 text-emerald-400 bg-slate-900'
                : 'border-slate-600 text-slate-500 bg-slate-900'
            }`}>
              {i < current ? (
                <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <polyline points="20 6 9 17 4 12" />
                </svg>
              ) : (
                i + 1
              )}
            </div>
            <span className={`max-w-full text-center text-xs leading-tight break-words ${i === current ? 'text-emerald-400' : 'text-slate-500'}`}>
              {step.label}
            </span>
          </>
        )
        const reached = i <= current
        return (
          <Fragment key={step.label}>
            {reached && step.path ? (
              <Link
                to={step.path}
                aria-current={i === current ? 'step' : undefined}
                className="flex flex-1 min-w-0 flex-col items-center gap-1 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500"
              >
                {content}
              </Link>
            ) : (
              <div className="flex flex-1 min-w-0 flex-col items-center gap-1" aria-disabled="true">
                {content}
              </div>
            )}
            {i < steps.length - 1 && (
              <div className={`w-4 shrink-0 h-0.5 mt-3.5 ${i < current ? 'bg-emerald-500' : 'bg-slate-700'}`} />
            )}
          </Fragment>
        )
      })}
    </nav>
  )
}

function CredentialStatusHint({ status }: { status: string }) {
  if (status === 'checking') return <p className="text-slate-500 text-xs">Checking site credentials...</p>
  if (status === 'verified') return <p className="text-emerald-500 text-xs">Site credentials verified</p>
  if (status === 'invalid') return <p className="text-red-400 text-xs">Site ID or bootstrap key is incorrect.</p>
  if (status === 'unavailable') return <p className="text-amber-400 text-xs">Unable to verify site credentials. Please try again.</p>
  return null
}

function NameStatusHint({ credentialStatus, nameStatus }: { credentialStatus: string; nameStatus: string }) {
  if (credentialStatus !== 'verified') {
    return <p className="text-slate-500 text-xs">Verify the Site ID and bootstrap key first.</p>
  }
  if (nameStatus === 'checking') return <p className="text-slate-500 text-xs">Checking name availability…</p>
  if (nameStatus === 'available') return <p className="text-emerald-500 text-xs">Name available</p>
  if (nameStatus === 'taken') {
    return <p className="text-red-400 text-xs">Name already in use in this site — pick a different name.</p>
  }
  return null
}

function setupOsOptions(deviceOs: string) {
  const options = [
    { value: 'auto', label: 'Auto-detect' },
    { value: 'windows', label: 'Windows' },
    { value: 'linux', label: 'Linux' },
    { value: 'mac', label: 'macOS' },
    { value: 'android', label: 'Android' },
    { value: 'ios', label: 'iOS' },
    { value: 'web', label: 'Web Browser' },
  ]
  const known = options.some((option) => option.value === deviceOs)
  if (deviceOs && !known) options.push({ value: deviceOs, label: deviceOs })
  return options
}

function setupOsHint(deviceOs: string, detectedOs: string | null): string | undefined {
  if (deviceOs !== 'auto') return undefined
  return detectedOs ? `Detected: ${detectedOs}` : 'Detect the operating system automatically.'
}

function Step1() {
  const navigate = useNavigate()
  const { setupState, setSetupState } = useApp()
  const [siteId, setSiteId] = useState(setupState.siteId)
  const [deviceName, setDeviceName] = useState(setupState.deviceName)
  const [deviceType, setDeviceType] = useState(setupState.deviceType)
  const [deviceOs, setDeviceOs] = useState(setupState.deviceOs)
  const [detectedOs, setDetectedOs] = useState<string | null>(null)
  const catalog = useDeviceCatalog()
  const [bootstrapKey, setBootstrapKey] = useState(setupState.bootstrapKey)
  const [credentialStatus, setCredentialStatus] = useState<'idle' | 'checking' | 'verified' | 'invalid' | 'unavailable'>('idle')
  const [nameStatus, setNameStatus] = useState<'idle' | 'checking' | 'available' | 'taken'>('idle')

  // Keep Auto-detect selected by default while previewing what will be
  // resolved on Next. Users can still pick another OS from the themed list.
  useEffect(() => {
    let cancelled = false
    detectOS().then((detected) => {
      if (!cancelled && detected && detected !== 'web' && detected !== 'Unknown') {
        setDetectedOs(detected)
      }
    })
    return () => { cancelled = true }
  }, [])

  // Filter role choices by the OS that will actually be submitted. While the
  // selector is on Auto-detect, use the detected OS so macOS/Windows/Linux/
  // Android all present the same taxonomy-driven list instead of every role.
  const effectiveOs =
    deviceOs === 'auto' ? detectedOs : deviceOs === 'web' ? null : deviceOs
  const family = osFamilyFromDetails(effectiveOs)
  const roles = rolesForFamily(catalog, family)
  const roleKeys = roles.map((role) => role.key)

  const handleOsChange = (nextOs: string) => {
    setDeviceOs(nextOs)
    const nextFamily = osFamilyFromDetails(nextOs === 'auto' ? detectedOs : nextOs)
    const nextRoles = rolesForFamily(catalog, nextFamily)
    if (deviceType && !nextRoles.some((role) => role.key === deviceType)) {
      setDeviceType('')
    }
  }

  useEffect(() => {
    if (!siteId.trim() || !bootstrapKey.trim()) return
    let cancelled = false
    const timer = setTimeout(async () => {
      setCredentialStatus('checking')
      try {
        const res = await verifyBootstrapCredentials({
          site_id: siteId.trim(),
          bootstrap_key: bootstrapKey.trim(),
        })
        if (!cancelled) setCredentialStatus(res.verified ? 'verified' : 'invalid')
      } catch {
        if (!cancelled) setCredentialStatus('unavailable')
      }
    }, 500)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [siteId, bootstrapKey])

  useEffect(() => {
    if (credentialStatus !== 'verified' || !deviceName.trim()) return
    let cancelled = false
    const timer = setTimeout(async () => {
      setNameStatus('checking')
      try {
        const res = await checkDeviceName({
          site_id: siteId.trim(),
          bootstrap_key: bootstrapKey.trim(),
          device_name: deviceName.trim(),
        })
        if (!cancelled) setNameStatus(res.available ? 'available' : 'taken')
      } catch {
        if (!cancelled) setNameStatus('idle')
      }
    }, 500)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [credentialStatus, siteId, bootstrapKey, deviceName])

  const handleNext = async () => {
    const resolvedOs = deviceOs === 'auto' ? await detectOS() : deviceOs
    const allowedRoles = rolesForFamily(catalog, osFamilyFromDetails(resolvedOs))
    const resolvedType = allowedRoles.some((role) => role.key === deviceType)
      ? deviceType
      : ''
    if (!resolvedType) return
    setSetupState({ siteId, deviceName, deviceType: resolvedType, deviceOs: resolvedOs, bootstrapKey, backendUrl: setupState.backendUrl })
    navigate('/method')
  }

  return (
    <div className="flex flex-col gap-5 w-full">
      <div className="text-center">
        <h2 className="text-slate-200 font-semibold text-base">Welcome! Let's set up your device.</h2>
        <p className="text-slate-400 text-xs mt-1">This only takes a minute.</p>
      </div>

      <div className="flex flex-col gap-1">
        <label className="text-slate-300 text-sm font-medium">
          Site ID <span className="text-red-400">*</span>
        </label>
        <input
          type="text"
          value={siteId}
          onChange={e => {
            setSiteId(e.target.value)
            setCredentialStatus('idle')
            setNameStatus('idle')
          }}
          placeholder="Enter your Site ID"
          className="w-full px-3 py-2.5 rounded-lg bg-slate-700 border border-slate-600 text-slate-100 placeholder-slate-500 text-sm focus:outline-none focus:border-emerald-500 transition-colors"
        />
        <p className="text-slate-500 text-xs">
          {siteId.trim()
            ? 'Enter the bootstrap key provided by your administrator to verify this site.'
            : 'Provided by your IT administrator.'}
        </p>
      </div>

      <div className="flex flex-col gap-1">
        <label className="text-slate-300 text-sm font-medium">
          Bootstrap Key <span className="text-red-400">*</span>
        </label>
        <input
          type="text"
          value={bootstrapKey}
          onChange={e => {
            setBootstrapKey(e.target.value)
            setCredentialStatus('idle')
            setNameStatus('idle')
          }}
          placeholder="Enter your Bootstrap Key"
          className="w-full px-3 py-2.5 rounded-lg bg-slate-700 border border-slate-600 text-slate-100 placeholder-slate-500 text-sm focus:outline-none focus:border-emerald-500 transition-colors"
        />
        <p className="text-slate-500 text-xs">
          Provided by your IT administrator. For emulator testing use the dev key: <span className="text-slate-400">homepot-dev-emulator-key</span>.
        </p>
        <CredentialStatusHint status={credentialStatus} />
      </div>

      <div className="flex flex-col gap-1">
        <label className="text-slate-300 text-sm font-medium">
          Device Name <span className="text-red-400">*</span>
        </label>
        <input
          type="text"
          value={deviceName}
          onChange={e => {
            setDeviceName(e.target.value)
            setNameStatus('idle')
          }}
          placeholder="e.g. Device-001"
          disabled={credentialStatus !== 'verified'}
          className="w-full px-3 py-2.5 rounded-lg bg-slate-700 border border-slate-600 text-slate-100 placeholder-slate-500 text-sm focus:outline-none focus:border-emerald-500 transition-colors"
        />
        <NameStatusHint credentialStatus={credentialStatus} nameStatus={nameStatus} />
      </div>

      <ThemeSelect
        id="setup-device-type"
        label="Device Role"
        required
        value={deviceType}
        onChange={setDeviceType}
        options={[
          { value: '', label: 'Select a role' },
          ...roles.map(role => ({ value: role.key, label: role.label })),
        ]}
        hint={
          family
            ? 'Roles are filtered for the selected or detected operating system.'
            : 'Choose a role for this device.'
        }
      />

      <ThemeSelect
        id="setup-device-os"
        label="Operating System"
        required
        value={deviceOs}
        onChange={handleOsChange}
        options={setupOsOptions(deviceOs)}
        hint={setupOsHint(deviceOs, detectedOs)}
      />

      <button
        onClick={handleNext}
        disabled={
          credentialStatus !== 'verified'
          || nameStatus !== 'available'
          || !deviceType
          || !roleKeys.includes(deviceType)
        }
        className="w-full py-3 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-700 disabled:text-slate-500 disabled:cursor-not-allowed text-white font-semibold text-sm transition-colors"
      >
        Next →
      </button>
    </div>
  )
}

function ReviewSummary({
  useEmulator,
  emulatorLabel,
  siteId,
  deviceName,
  deviceRoleLabel,
  deviceOs,
}: {
  useEmulator: boolean | null
  emulatorLabel: string
  siteId: string
  deviceName: string
  deviceRoleLabel: string
  deviceOs: string
}) {
  return (
    <div className="w-full bg-slate-700 rounded-lg p-3 text-left text-sm space-y-1">
      <div className="flex justify-between">
        <span className="text-slate-400">Setup Method</span>
        <span className="text-slate-200 font-medium">
          {useEmulator ? 'Simulated device (desktop app)' : 'Physical device'}
        </span>
      </div>
      {useEmulator && (
        <div className="flex justify-between">
          <span className="text-slate-400">Simulated Device Profile</span>
          <span className="text-slate-200 font-medium">{emulatorLabel}</span>
        </div>
      )}
      <div className="flex justify-between">
        <span className="text-slate-400">Site ID</span>
        <span className="text-slate-200 font-medium">{siteId}</span>
      </div>
      <div className="flex justify-between">
        <span className="text-slate-400">Device Name</span>
        <span className="text-slate-200 font-medium">{deviceName || '—'}</span>
      </div>
      <div className="flex justify-between">
        <span className="text-slate-400">Device Role</span>
        <span className="text-slate-200 font-medium">{deviceRoleLabel}</span>
      </div>
      <div className="flex justify-between">
        <span className="text-slate-400">Operating System</span>
        <span className="text-slate-200 font-medium capitalize">{deviceOs}</span>
      </div>
    </div>
  )
}

function CompletionButtonContent({
  loading,
  useEmulator,
  provisionedLocally,
}: {
  loading: boolean
  useEmulator: boolean | null
  provisionedLocally: boolean
}) {
  if (loading) {
    return (
      <>
        <span className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
        {useEmulator ? 'Launching...' : 'Provisioning...'}
      </>
    )
  }
  if (provisionedLocally) return <>Continue to Dashboard</>
  return <>{useEmulator ? 'Launch Simulated Device' : 'Complete Setup'}</>
}

function EmulatorUnavailableNote({
  useEmulator,
  emulatorAvailable,
  androidShell,
}: {
  useEmulator: boolean | null
  emulatorAvailable: boolean
  androidShell: boolean
}) {
  if (!useEmulator || emulatorAvailable) return null
  return (
    <p className="w-full text-left text-xs text-amber-400">
      Simulated device launch requires the Electron desktop app.
      {androidShell
        ? ' The Android app cannot start a local simulator.'
        : ' Browser mode cannot start a local simulator.'}
    </p>
  )
}

function ReviewStep({ onBack }: { onBack: () => void }) {
  const navigate = useNavigate()
  const { setupState, setSetupState, useEmulator, emulatorType, setIsProvisioned, setIsEmulatorRunning } = useApp()
  const { siteId, deviceName, deviceType, deviceOs, bootstrapKey } = setupState
  const [loading, setLoading] = useState(false)
  const [provisionedLocally, setProvisionedLocally] = useState(Boolean(setupState.credentialsSaved))
  const [error, setError] = useState('')
  const catalog = useDeviceCatalog()
  const isDev = import.meta.env.DEV
  const selectedEmulator = EMULATOR_TYPES.find(t => t.value === emulatorType)
  const emulatorAvailable = Boolean(window.electronAPI?.emulator)
  const androidShell = isAndroidAppShell()

  const legacyType = roleToLegacyType(deviceType, catalog)
  const deviceRoleLabel =
    catalog?.roles?.find((role) => role.key === deviceType)?.label
    || formatDeviceType(deviceType)

  function markCredentialsSaved() {
    setProvisionedLocally(true)
    setSetupState({ ...setupState, credentialsSaved: true })
  }

  async function startProvisionedAgent(): Promise<boolean> {
    if (!isAndroidNativeAgentAvailable()) return true
    try {
      const status = await startAndroidAgent()
      if (status?.state === 'error') {
        throw new Error(
          status.lastRuntimeError || status.lastBackendError || 'Agent reported an error state',
        )
      }
      return true
    } catch (err) {
      setProvisionedLocally(true)
      setIsProvisioned(true)
      setLoading(false)
      setError(
        `Device provisioned, but the embedded agent could not start: ${
          err instanceof Error ? err.message : 'unknown error'
        }. Continue to the Dashboard to retry or review status.`,
      )
      return false
    }
  }

  async function finishProvisioning() {
    setLoading(false)
    setIsProvisioned(true)
    navigate('/home')
  }

  async function completeEmulatorSetup() {
    if (!window.electronAPI?.emulator) {
      throw new Error('Simulated device launch requires the Electron desktop app.')
    }
    const config = {
      emulatorType,
      backendUrl: setupState.backendUrl || backendBaseUrl,
      siteId,
      bootstrapKey,
      deviceName: deviceName || 'Emulated Device',
      deviceType: legacyType,
    }
    const result = await window.electronAPI.emulator.start(config)
    await credentialStorage.save({
      deviceId: result.deviceId,
      apiKey: result.apiKey,
      siteId,
      deviceName: deviceName || 'Emulated Device',
      deviceType,
      deviceOs,
      enrollmentMethod: 'emulated',
    })
    setLoading(false)
    setIsEmulatorRunning(true)
    setIsProvisioned(true)
    navigate('/home')
  }

  async function completeBrowserDevSetup() {
    await credentialStorage.save({
      deviceId: `dev-device-${Date.now()}`,
      apiKey: `dev-api-key-${crypto.randomUUID()}`,
      siteId: siteId || 'dev-site',
      deviceName: deviceName || 'Dev Device',
      deviceType,
      deviceOs,
      enrollmentMethod: 'self-enrolled',
    })
    markCredentialsSaved()
    if (!(await startProvisionedAgent())) return
    await finishProvisioning()
  }

  async function completeBackendSetup() {
    const reqBody = {
      site_id: siteId,
      bootstrap_key: bootstrapKey,
      device_name: deviceName || 'My Device',
      device_type: legacyType,
      device_role: deviceType,
      os_details: deviceOs,
    }
    const d = await bootstrapProvision(reqBody)
    if (!d?.device_id || !d?.api_key) {
      throw new Error('Provisioning response did not include device credentials.')
    }
    await credentialStorage.save({
      deviceId: d.device_id,
      apiKey: d.api_key,
      siteId,
      deviceName: deviceName || 'My Device',
      deviceType,
      deviceOs,
      enrollmentMethod: 'self-enrolled',
      backendUrl: setupState.backendUrl || backendBaseUrl,
    })
    markCredentialsSaved()
    if (!(await startProvisionedAgent())) return
    await window.electronAPI?.agent.start()
    void recordAndroidAppEvent('info', 'setup', 'Device setup completed')
    await finishProvisioning()
  }

  async function handleComplete() {
    if (provisionedLocally) {
      navigate('/home')
      return
    }
    setLoading(true)
    setError('')
    try {
      if (useEmulator) {
        await completeEmulatorSetup()
        return
      }
      // Plain browser-only Vite runs have no desktop agent or credential store,
      // so keep a local simulation there. The Electron source app must always
      // provision with the backend and start its agent, just like packaged builds.
      if (isDev && !window.electronAPI) {
        await completeBrowserDevSetup()
        return
      }
      await completeBackendSetup()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Provisioning failed.')
      setLoading(false)
    }
  }

  return (
    <div className="flex flex-col gap-5 w-full items-center text-center">
      <div className="w-16 h-16 rounded-full bg-emerald-900 border-2 border-emerald-500 flex items-center justify-center">
        <svg className="h-8 w-8 text-emerald-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <polyline points="20 6 9 17 4 12" />
        </svg>
      </div>

      <div>
        <h2 className="text-slate-200 font-semibold text-base">Review Settings</h2>
        <p className="text-slate-400 text-xs mt-1">Please confirm your device details before provisioning.</p>
      </div>

      <ReviewSummary
        useEmulator={useEmulator}
        emulatorLabel={selectedEmulator?.label ?? emulatorType}
        siteId={siteId}
        deviceName={deviceName}
        deviceRoleLabel={deviceRoleLabel}
        deviceOs={deviceOs}
      />

      <div className="w-full flex gap-3 mt-2">
        <button
          onClick={onBack}
          disabled={loading}
          className="flex-1 py-3 rounded-lg border border-slate-600 text-slate-300 hover:text-white hover:bg-slate-700 disabled:opacity-60 font-semibold text-sm transition-colors"
        >
          Edit
        </button>
        <button
          onClick={handleComplete}
          disabled={loading || (useEmulator === true && !emulatorAvailable)}
          className="flex-[2] py-3 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-60 text-white font-semibold text-sm transition-colors flex items-center justify-center gap-2"
        >
          <CompletionButtonContent
            loading={loading}
            useEmulator={useEmulator}
            provisionedLocally={provisionedLocally}
          />
        </button>
      </div>
      <EmulatorUnavailableNote
        useEmulator={useEmulator}
        emulatorAvailable={emulatorAvailable}
        androidShell={androidShell}
      />
      {error && <p className="w-full text-left text-xs text-red-400">{error}</p>}
    </div>
  )
}

function EmulatorConfigStep() {
  const navigate = useNavigate()
  const { emulatorType, setEmulatorType, setUseEmulator, setSetupState, setupState } = useApp()
  const selected = EMULATOR_TYPES.find(t => t.value === emulatorType) ?? EMULATOR_TYPES[0]
  const defaultBackendUrl = backendBaseUrl
  const [backendUrl, setBackendUrl] = useState(setupState.backendUrl || defaultBackendUrl)

  const handleNext = () => {
    setUseEmulator(true)
    setSetupState({
      ...setupState,
      deviceType: selected.deviceType,
      deviceOs: selected.os,
      backendUrl: backendUrl.trim() || defaultBackendUrl,
    })
    navigate('/setup/review')
  }

  return (
    <div className="flex flex-col gap-5 w-full">
      <div className="text-center">
        <h2 className="text-slate-200 font-semibold text-base">Configure Simulated Device</h2>
        <p className="text-slate-400 text-xs mt-1">Choose the simulated device profile.</p>
      </div>

      <div className="flex flex-col gap-2">
        {EMULATOR_TYPES.map(t => (
          <button
            key={t.value}
            onClick={() => setEmulatorType(t.value)}
            className={`w-full text-left px-4 py-3 rounded-lg border-2 transition-colors ${
              emulatorType === t.value
                ? 'border-emerald-500 bg-slate-700'
                : 'border-slate-600 bg-slate-700/50 hover:border-slate-500'
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="text-slate-200 font-medium text-sm">{t.label}</span>
              {emulatorType === t.value && (
                <span className="text-emerald-400 text-sm">Done</span>
              )}
            </div>
            <p className="text-slate-400 text-xs mt-1">{t.description}</p>
            <p className="text-slate-500 text-xs">{t.os}</p>
          </button>
        ))}
      </div>

      <div className="flex flex-col gap-1.5">
        <label htmlFor="emulator-backend-url" className="text-slate-300 text-xs font-medium">
          Backend URL
        </label>
        <input
          id="emulator-backend-url"
          type="text"
          value={backendUrl}
          onChange={e => setBackendUrl(e.target.value)}
          placeholder="http://192.168.1.176:8000"
          className="w-full px-3 py-2 rounded-lg bg-slate-700/70 border border-slate-600 text-slate-200 text-sm focus:outline-none focus:border-emerald-500"
        />
        <p className="text-slate-500 text-xs">
          The backend the emulator connects to. Use the host's LAN IP (e.g.
          <span className="text-slate-400"> http://192.168.1.176:8000</span>) when
          the backend runs on another machine (e.g. Windows/WSL) than this Mac.
        </p>
      </div>

      <div className="flex gap-3 mt-2">
        <button
          onClick={() => navigate('/method')}
          className="flex-1 py-3 rounded-lg border border-slate-600 text-slate-300 hover:text-white hover:bg-slate-700 font-semibold text-sm transition-colors"
        >
          Back
        </button>
        <button
          onClick={handleNext}
          className="flex-[2] py-3 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold text-sm transition-colors"
        >
          Next →
        </button>
      </div>
    </div>
  )
}

function ModeStep() {
  const navigate = useNavigate()
  const { useEmulator, setUseEmulator, emulatorType, setEmulatorType } = useApp()

  const handleNext = () => {
    if (useEmulator === null) return
    if (useEmulator) {
      if (!EMULATOR_TYPES.find(t => t.value === emulatorType)) {
        setEmulatorType(EMULATOR_TYPES[0].value)
      }
      navigate('/emulator')
    } else {
      navigate('/setup/review')
    }
  }

  return (
    <div className="flex flex-col gap-5 w-full">
      <div className="text-center">
        <h2 className="text-slate-200 font-semibold text-base">Setup Method</h2>
        <p className="text-slate-400 text-xs mt-1">Choose how to set up this device.</p>
      </div>

      <div className="flex flex-col gap-3">
        <button
          onClick={() => setUseEmulator(false)}
          aria-pressed={useEmulator === false}
          className={`w-full text-left px-4 py-4 rounded-lg border-2 transition-colors ${
            useEmulator === false ? 'border-emerald-500 bg-slate-700' : 'border-slate-600 bg-slate-700/50 hover:border-slate-500'
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-slate-200 font-medium text-sm">Set up a real device</span>
            {useEmulator === false && <span className="text-emerald-400 text-sm">Selected</span>}
          </div>
          <p className="text-slate-400 text-xs mt-1">Provision this physical device with the verified setup details.</p>
        </button>

        <button
          onClick={() => setUseEmulator(true)}
          aria-pressed={useEmulator === true}
          className={`w-full text-left px-4 py-4 rounded-lg border-2 transition-colors ${
            useEmulator ? 'border-emerald-500 bg-slate-700' : 'border-slate-600 bg-slate-700/50 hover:border-slate-500'
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-slate-200 font-medium text-sm">Launch simulated device (desktop app)</span>
            {useEmulator && <span className="text-emerald-400 text-sm">Selected</span>}
          </div>
          <p className="text-slate-400 text-xs mt-1">Start a simulated device on Windows, macOS, or Linux. Requires the Electron desktop app.</p>
        </button>
      </div>

      <div className="flex gap-3 mt-2">
        <button
          onClick={() => navigate('/setup')}
          className="flex-1 py-3 rounded-lg border border-slate-600 text-slate-300 hover:text-white hover:bg-slate-700 font-semibold text-sm transition-colors"
        >
          Back
        </button>
        <button
          onClick={handleNext}
          disabled={useEmulator === null}
          className="flex-[2] py-3 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-700 disabled:text-slate-500 disabled:cursor-not-allowed text-white font-semibold text-sm transition-colors"
        >
          Next →
        </button>
      </div>
    </div>
  )
}

function isSetupComplete(setupState: SetupState): boolean {
  return Boolean(
    setupState.siteId.trim()
      && setupState.bootstrapKey.trim()
      && setupState.deviceName.trim()
      && setupState.deviceType
      && setupState.deviceOs,
  )
}

function wizardRouteState(pathname: string, setupState: SetupState, useEmulator: boolean | null) {
  const isReview = pathname === '/setup/review'
  const isEmulatorConfig = pathname === '/emulator'
  const isMode = pathname === '/method'
  const requiresSetup = isMode || isEmulatorConfig || isReview
  const requiresMethod = isEmulatorConfig || isReview
  const redirectToSetup = requiresSetup && !isSetupComplete(setupState)
  const redirectToMethod =
    requiresMethod && (useEmulator === null || (isEmulatorConfig && !useEmulator))
  let stepIndex = 0
  if (isMode) stepIndex = 1
  else if (isEmulatorConfig) stepIndex = 2
  else if (isReview) stepIndex = useEmulator ? 3 : 2
  return {
    isReview,
    isEmulatorConfig,
    isMode,
    isInitialStep: !isReview && !isMode && !isEmulatorConfig,
    redirectToSetup,
    redirectToMethod,
    stepIndex,
  }
}

function wizardSteps(useEmulator: boolean | null): SetupStep[] {
  if (useEmulator === true) {
    return [
      { label: 'Device Setup', path: '/setup' },
      { label: 'Method', path: '/method' },
      { label: 'Simulator', path: '/emulator' },
      { label: 'Complete', path: '/setup/review' },
    ]
  }
  if (useEmulator === false) {
    return [
      { label: 'Device Setup', path: '/setup' },
      { label: 'Method', path: '/method' },
      { label: 'Complete', path: '/setup/review' },
    ]
  }
  return [
    { label: 'Device Setup', path: '/setup' },
    { label: 'Method', path: '/method' },
    { label: 'Configuration' },
    { label: 'Complete' },
  ]
}

function WizardStepView({
  route,
  navigate,
  useEmulator,
}: {
  route: ReturnType<typeof wizardRouteState>
  navigate: ReturnType<typeof useNavigate>
  useEmulator: boolean | null
}) {
  if (route.isReview) {
    return <ReviewStep onBack={() => navigate(useEmulator ? '/emulator' : '/method')} />
  }
  if (route.isEmulatorConfig) return <EmulatorConfigStep />
  if (route.isMode) return <ModeStep />
  return <Step1 />
}

export default function SetupWizard() {
  const navigate = useNavigate()
  const location = useLocation()
  const { setupState, useEmulator } = useApp()
  const route = wizardRouteState(location.pathname, setupState, useEmulator)
  const steps = wizardSteps(useEmulator)

  useEffect(() => {
    if (route.redirectToSetup) navigate('/setup', { replace: true })
    else if (route.redirectToMethod) navigate('/method', { replace: true })
  }, [navigate, route.redirectToMethod, route.redirectToSetup])

  if (route.redirectToSetup || route.redirectToMethod) return null

  return (
    <div className="app-scroll-viewport bg-slate-900 flex items-center justify-center font-sans">
      <div className="w-full max-w-sm bg-slate-800 rounded-2xl shadow-2xl border border-slate-700 p-6 flex flex-col gap-6">

        <div className="flex flex-col items-center gap-1">
          <h1 className="text-slate-200 font-bold text-lg tracking-wide">HOMEPOT Agent</h1>
          <p className="text-slate-500 text-xs">Device Setup</p>
        </div>

        <StepIndicator current={route.stepIndex} steps={steps} />

        <div className="border-t border-slate-700 pt-4">
          {route.isInitialStep && (
            <div className="mb-4">
              <button
                onClick={() => navigate('/claim')}
                className="w-full py-2 bg-blue-600 hover:bg-blue-700 rounded-lg text-sm font-medium transition-colors"
              >
                Have a claim token? Click here to claim
              </button>
              <p className="text-center text-slate-500 text-xs mt-2">or set up a new device below</p>
              <div className="mt-3 mb-2 border-t border-slate-700" />
            </div>
          )}

          <WizardStepView route={route} navigate={navigate} useEmulator={useEmulator} />
        </div>

        <p className="text-center text-slate-600 text-xs">
          Step {route.stepIndex + 1} of {steps.length}
        </p>
      </div>
    </div>
  )
}
