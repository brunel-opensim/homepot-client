/**
 * Credential-storage abstraction for device credentials.
 *
 * The plaintext API key is returned **only** at issuance or rotation.
 * This abstraction ensures the same higher-level workflow works across
 * development simulations and production platforms.
 *
 * Implementations:
 * - `SimulationStorage`  — sessionStorage/localStorage (for dev/testing)
 * - `LinuxFileStorage`   — file on disk with strict permissions (0600)
 * - `ElectronStorage`    — Electron main-process credentials store
 * - `AndroidKeystoreStorage` — Android Keystore-backed encrypted native store
 * - `WindowsCredManager` — placeholder for Windows Credential Manager / DPAPI
 */

import { Capacitor, registerPlugin } from '@capacitor/core'

interface HomepotSecureStorePlugin {
  secureGet(options: { key: string }): Promise<{ value: string | null }>
  secureSetMany(options: { values: Record<string, string> }): Promise<void>
  secureRemove(options: { keys: string[] }): Promise<void>
  secureKeys(): Promise<{ keys: string[] }>
}

const SecureStore = registerPlugin<HomepotSecureStorePlugin>('HomepotAgent')

// ---------------------------------------------------------------------------
// Electron API type declaration
// ---------------------------------------------------------------------------

declare global {
  interface Window {
    electronAPI?: {
      credentials: {
        save(data: Record<string, string>): Promise<boolean>
        getAll(): Promise<Record<string, string>>
        get(key: string): Promise<string | null>
        clear(): Promise<boolean>
        isProvisioned(): Promise<boolean>
      }
      device: {
        identity(): Promise<{ deviceId: string; machineId: string }>
        dna(): Promise<{ hostname: string; platform: string; release: string; mac: string; ip: string }>
      }
      app: {
        getVersion(): Promise<string>
        getRecentLogs(limit?: number): Promise<Array<{
          id: string
          timestamp: string
          level: 'info' | 'warning' | 'error'
          category: string
          message: string
        }>>
        checkForUpdates(): Promise<UpdateCheckResult>
        updateNow(): Promise<{
          status: 'checking' | 'downloading' | 'updating' | 'downloaded' | 'disabled' | 'error'
          message?: string
          version?: string
          detail?: string
        }>
        getUpdateState(): Promise<UpdateStatePayload>
        getLoginItemSettings(): Promise<{ enabled: boolean; supported: boolean }>
        setLoginItemSettings(openAtLogin: boolean): Promise<{ enabled: boolean; ok: boolean }>
        onNavigate(callback: (path: string) => void): () => void
      }
      updates: {
        onStatus(callback: (payload: UpdateStatePayload) => void): () => void
      }
      emulator: {
        start(config: {
          emulatorType: string
          backendUrl: string
          siteId: string
          bootstrapKey: string
          deviceName: string
          mockMac?: string
          mockIp?: string
          mockHostname?: string
        }): Promise<{ deviceId: string; apiKey: string }>
        stop(): Promise<boolean>
        status(): Promise<{ running: boolean; pid: number | null; deviceId: string | null }>
        cleanup(): Promise<boolean>
      }
      agent: {
        start(): Promise<{ started: boolean }>
        status(): Promise<{ running: boolean; pid: number | null }>
        stop(): Promise<boolean>
        cleanup(): Promise<number>
      }
      elevation: {
        supported(): Promise<boolean>
        status(): Promise<{
          supported: boolean
          installed: boolean
          provisioned: boolean
          ops: string[]
        }>
        install(): Promise<{ installed: boolean; reason: string | null }>
        deprovision(): Promise<{ deprovisioned: boolean; reason: string | null }>
      }
    }
  }
}

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type BuildMode = 'packaged' | 'source' | 'none'

export interface SourceUpdateInfo {
  mode: 'source'
  root: string
  branch: string
  headSha: string
  behindCount: number
  aheadCount: number
  dirty: boolean
  fetchSucceeded: boolean
  latestTag: string | null
  currentTag: string | null
  error: string | null
}

export type UpdateState =
  | { kind: 'idle'; channel?: BuildMode }
  | { kind: 'checking'; channel?: BuildMode }
  | { kind: 'available'; version: string; detail?: string; channel?: 'packaged' | 'source' }
  | { kind: 'not-available'; detail?: string }
  | { kind: 'downloading'; percent: number }
  | { kind: 'updating'; detail?: string }
  | { kind: 'downloaded'; version: string; detail?: string }
  | { kind: 'error'; message: string }
  | { kind: 'disabled'; reason?: string }

export interface UpdateCheckResult {
  mode: BuildMode
  status: 'checking' | 'available' | 'not-available' | 'disabled' | 'error'
  currentVersion?: string
  version?: string
  detail?: string
  message?: string
  info?: SourceUpdateInfo
}

export interface UpdateStatePayload {
  state: UpdateState
  currentVersion: string
  mode: BuildMode
  lastCheckedAt?: string | null
}

export interface DeviceCredentials {
  deviceId: string
  apiKey: string
  siteId?: string
  deviceName?: string
  deviceType?: string
  deviceOs?: string
  enrollmentMethod?: string
  /** Base backend URL (no `/api/v1`); used to configure the on-device agent. */
  backendUrl?: string
}

// ---------------------------------------------------------------------------
// Abstract interface
// ---------------------------------------------------------------------------

export interface CredentialStorage {
  /** Persist credentials after a successful provision or claim. */
  save(creds: DeviceCredentials): Promise<void>

  /** Retrieve the stored API key.  Returns ``null`` if not provisioned. */
  getApiKey(): Promise<string | null>

  /** Retrieve the stored device ID.  Returns ``null`` if not provisioned. */
  getDeviceId(): Promise<string | null>

  /** Retrieve a metadata field by key. */
  getMetadata(key: string): Promise<string | null>

  /** Remove all stored credentials (unpair / factory-reset). */
  clear(): Promise<void>

  /** ``true`` if credentials are present (device is provisioned). */
  isProvisioned(): Promise<boolean>
}

// ---------------------------------------------------------------------------
// Simulation storage (sessionStorage + localStorage)
// ---------------------------------------------------------------------------

const LS_PREFIX = 'homepot_'
const SS_API_KEY = 'homepot_api_key'

function lsKey(key: string): string {
  return `${LS_PREFIX}${key}`
}

export class SimulationStorage implements CredentialStorage {
  async save(creds: DeviceCredentials): Promise<void> {
    localStorage.setItem(lsKey('device_id'), creds.deviceId)
    localStorage.setItem(lsKey('device_name'), creds.deviceName ?? '')
    localStorage.setItem(lsKey('device_type'), creds.deviceType ?? '')
    localStorage.setItem(lsKey('device_os'), creds.deviceOs ?? '')
    localStorage.setItem(lsKey('enrollment_method'), creds.enrollmentMethod ?? 'self-enrolled')
    if (creds.siteId) {
      localStorage.setItem(lsKey('site_id'), creds.siteId)
    }
    if (creds.backendUrl) {
      localStorage.setItem(lsKey('backend_url'), creds.backendUrl)
    }
    // API key goes to sessionStorage (cleared when tab closes)
    sessionStorage.setItem(SS_API_KEY, creds.apiKey)
  }

  async getApiKey(): Promise<string | null> {
    return sessionStorage.getItem(SS_API_KEY)
  }

  async getDeviceId(): Promise<string | null> {
    return localStorage.getItem(lsKey('device_id'))
  }

  async getMetadata(key: string): Promise<string | null> {
    return localStorage.getItem(lsKey(key))
  }

  async clear(): Promise<void> {
    const keysToRemove: string[] = []
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)
      if (k?.startsWith(LS_PREFIX)) keysToRemove.push(k)
    }
    keysToRemove.forEach((k) => localStorage.removeItem(k))
    sessionStorage.removeItem(SS_API_KEY)
  }

  async isProvisioned(): Promise<boolean> {
    return localStorage.getItem(lsKey('device_id')) !== null
  }
}

// ---------------------------------------------------------------------------
// Android Keystore-backed storage
// ---------------------------------------------------------------------------

/**
 * AndroidKeystoreStorage persists credentials through the HomepotAgent native
 * plugin. Values use the existing Capacitor Preferences key namespace so
 * Python and legacy onboarding data remain one copy, but the native store
 * encrypts values at rest with an Android Keystore AES-GCM key.
 */
export class AndroidKeystoreStorage implements CredentialStorage {
  private prefKey(key: string): string {
    return `${LS_PREFIX}${key}`
  }

  async save(creds: DeviceCredentials): Promise<void> {
    const values: Record<string, string> = {
      [this.prefKey('device_id')]: creds.deviceId,
      [this.prefKey('api_key')]: creds.apiKey,
      [this.prefKey('device_name')]: creds.deviceName ?? '',
      [this.prefKey('device_type')]: creds.deviceType ?? '',
      [this.prefKey('device_os')]: creds.deviceOs ?? '',
      [this.prefKey('enrollment_method')]: creds.enrollmentMethod ?? 'self-enrolled',
    }
    if (creds.siteId) values[this.prefKey('site_id')] = creds.siteId
    if (creds.backendUrl) values[this.prefKey('backend_url')] = creds.backendUrl
    await SecureStore.secureSetMany({ values })
  }

  async getApiKey(): Promise<string | null> {
    return this.getPref('api_key')
  }

  async getDeviceId(): Promise<string | null> {
    return this.getPref('device_id')
  }

  async getMetadata(key: string): Promise<string | null> {
    return this.getPref(key)
  }

  async clear(): Promise<void> {
    const { keys } = await SecureStore.secureKeys()
    const homepotKeys = keys.filter((key) => key.startsWith(LS_PREFIX))
    if (homepotKeys.length > 0) {
      await SecureStore.secureRemove({ keys: homepotKeys })
    }
  }

  async isProvisioned(): Promise<boolean> {
    return (await this.getDeviceId()) !== null
  }

  private async getPref(key: string): Promise<string | null> {
    const { value } = await SecureStore.secureGet({ key: this.prefKey(key) })
    return value ?? null
  }
}

// ---------------------------------------------------------------------------
// Linux file storage (file on disk with strict permissions)
// ---------------------------------------------------------------------------

/**
 * LinuxFileStorage stores credentials in a JSON file at ``~/.homepot/credentials``
 * with ``0600`` permissions.  Falls back to ``SimulationStorage`` if the
 * filesystem API is unavailable (browser environment).
 */
export class LinuxFileStorage implements CredentialStorage {
  private fallback: SimulationStorage
  private filePath = ''

  constructor() {
    this.fallback = new SimulationStorage()
    // Attempt to resolve a writable path (only in Node/Electron/Tauri)
    try {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const os = require('os') as { homedir(): string }
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const path = require('path') as { join(...parts: string[]): string }
      this.filePath = path.join(os.homedir(), '.homepot', 'credentials')
    } catch {
      // Browser environment — use simulation storage
    }
  }

  private async readFile(): Promise<Record<string, string> | null> {
    if (!this.filePath) return null
    try {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const fs = require('fs') as {
        existsSync(p: string): boolean
        readFileSync(p: string, enc: string): string
        mkdirSync(p: string, opts: { recursive: boolean }): void
        writeFileSync(p: string, data: string, opts: { mode: number }): void
        chmodSync(p: string, mode: number): void
      }
      if (!fs.existsSync(this.filePath)) return null
      const raw = fs.readFileSync(this.filePath, 'utf-8')
      return JSON.parse(raw) as Record<string, string>
    } catch {
      return null
    }
  }

  private async writeFile(data: Record<string, string>): Promise<void> {
    if (!this.filePath) return
    try {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const fs = require('fs') as {
        existsSync(p: string): boolean
        mkdirSync(p: string, opts: { recursive: boolean }): void
        writeFileSync(p: string, data: string, opts: { mode: number }): void
        chmodSync(p: string, mode: number): void
      }
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const path = require('path') as { dirname(p: string): string }
      const dir = path.dirname(this.filePath)
      if (!fs.existsSync(dir)) {
        fs.mkdirSync(dir, { recursive: true })
      }
      fs.writeFileSync(this.filePath, JSON.stringify(data, null, 2), { mode: 0o600 })
      fs.chmodSync(this.filePath, 0o600)
    } catch {
      // Fallback to simulation storage
      await this.fallback.clear()
    }
  }

  async save(creds: DeviceCredentials): Promise<void> {
    if (this.filePath) {
      const data: Record<string, string> = {
        device_id: creds.deviceId,
        api_key: creds.apiKey,
      }
      if (creds.siteId) data.site_id = creds.siteId
      if (creds.deviceName) data.device_name = creds.deviceName
      if (creds.deviceType) data.device_type = creds.deviceType
      if (creds.deviceOs) data.device_os = creds.deviceOs
      if (creds.enrollmentMethod) data.enrollment_method = creds.enrollmentMethod
      if (creds.backendUrl) data.backend_url = creds.backendUrl
      await this.writeFile(data)
    }
    // Also save to simulation storage for backward compat
    await this.fallback.save(creds)
  }

  async getApiKey(): Promise<string | null> {
    if (this.filePath) {
      const data = await this.readFile()
      if (data?.api_key) return data.api_key
    }
    return this.fallback.getApiKey()
  }

  async getDeviceId(): Promise<string | null> {
    if (this.filePath) {
      const data = await this.readFile()
      if (data?.device_id) return data.device_id
    }
    return this.fallback.getDeviceId()
  }

  async getMetadata(key: string): Promise<string | null> {
    if (this.filePath) {
      const data = await this.readFile()
      if (data?.[key]) return data[key]
    }
    return this.fallback.getMetadata(key)
  }

  async clear(): Promise<void> {
    if (this.filePath) {
      try {
        // eslint-disable-next-line @typescript-eslint/no-require-imports
        const fs = require('fs') as { existsSync(p: string): boolean; unlinkSync(p: string): void }
        if (fs.existsSync(this.filePath)) {
          fs.unlinkSync(this.filePath)
        }
      } catch {
        // ignore
      }
    }
    await this.fallback.clear()
  }

  async isProvisioned(): Promise<boolean> {
    if (this.filePath) {
      const data = await this.readFile()
      if (data?.device_id) return true
    }
    return this.fallback.isProvisioned()
  }
}

// ---------------------------------------------------------------------------
// Electron IPC storage (native desktop)
// ---------------------------------------------------------------------------

export class ElectronStorage implements CredentialStorage {
  private api: NonNullable<Window['electronAPI']>['credentials']

  constructor() {
    this.api = window.electronAPI!.credentials
  }

  async save(creds: DeviceCredentials): Promise<void> {
    const data: Record<string, string> = {
      device_id: creds.deviceId,
      api_key: creds.apiKey,
    }
    if (creds.siteId) data.site_id = creds.siteId
    if (creds.deviceName) data.device_name = creds.deviceName
    if (creds.deviceType) data.device_type = creds.deviceType
    if (creds.deviceOs) data.device_os = creds.deviceOs
    if (creds.enrollmentMethod) data.enrollment_method = creds.enrollmentMethod
    if (creds.backendUrl) data.backend_url = creds.backendUrl
    await this.api.save(data)
  }

  async getApiKey(): Promise<string | null> {
    return this.api.get('api_key')
  }

  async getDeviceId(): Promise<string | null> {
    return this.api.get('device_id')
  }

  async getMetadata(key: string): Promise<string | null> {
    return this.api.get(key)
  }

  async clear(): Promise<void> {
    await this.api.clear()
  }

  async isProvisioned(): Promise<boolean> {
    return this.api.isProvisioned()
  }
}

// ---------------------------------------------------------------------------
// Platform-aware factory
// ---------------------------------------------------------------------------

/**
 * Returns the appropriate ``CredentialStorage`` implementation for the
 * current platform.
 *
 * - **Linux** (Node/Electron/Tauri) → ``LinuxFileStorage``
 * - **Capacitor Android** → ``AndroidKeystoreStorage``
 * - **Browser** → ``SimulationStorage``
 * - **Windows** → ``WindowsCredManager`` *(placeholder, falls back to simulation)*
 * - **Android browser** → ``SimulationStorage`` *(no native persistent store)*
 */
export function createCredentialStorage(): CredentialStorage {
  // Electron native desktop — use IPC bridge to main process
  if (typeof window !== 'undefined' && window.electronAPI) {
    return new ElectronStorage()
  }

  // Capacitor Android shell — persist across app restarts via Keystore.
  if (Capacitor.isNativePlatform() && Capacitor.getPlatform() === 'android') {
    return new AndroidKeystoreStorage()
  }

  // In a browser context (no Node.js access), use simulation
  if (typeof window !== 'undefined' && typeof document !== 'undefined') {
    if (navigator.userAgent?.toLowerCase().includes('android')) {
      console.warn('[credentialStorage] Android browser mode uses SimulationStorage; install the Android shell for persistent credentials')
      return new SimulationStorage()
    }
    return new SimulationStorage()
  }

  // Server-side / Electron / Tauri — detect platform
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const os = require('os') as { platform(): string }
    const platform = os.platform()
    if (platform === 'linux') {
      return new LinuxFileStorage()
    }
    if (platform === 'win32') {
      console.warn('[credentialStorage] Windows Credential Manager not yet implemented; using LinuxFileStorage')
      return new LinuxFileStorage()
    }
  } catch {
    // Fallback
  }

  return new SimulationStorage()
}

// ---------------------------------------------------------------------------
// Singleton instance
// ---------------------------------------------------------------------------

/** Application-wide credential storage instance. */
export const credentialStorage: CredentialStorage = createCredentialStorage()
