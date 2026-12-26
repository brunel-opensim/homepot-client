import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const mockSecureStore = vi.hoisted(() => {
  const values = new Map<string, string>()
  const plugin = {
    secureSetMany: vi.fn(async ({ values: updates }: { values: Record<string, string> }) => {
      Object.entries(updates).forEach(([key, value]) => values.set(key, value))
    }),
    secureGet: vi.fn(async ({ key }: { key: string }) => ({
      value: values.has(key) ? values.get(key)! : null,
    })),
    secureRemove: vi.fn(async ({ keys }: { keys: string[] }) => {
      keys.forEach((key) => values.delete(key))
    }),
    secureKeys: vi.fn(async () => ({ keys: Array.from(values.keys()) })),
  }
  return { values, plugin }
})

const mockCapacitor = vi.hoisted(() => ({
  native: false,
  platform: 'web',
}))

vi.mock('@capacitor/core', () => ({
  Capacitor: {
    isNativePlatform: () => mockCapacitor.native,
    getPlatform: () => mockCapacitor.platform,
  },
  registerPlugin: vi.fn(() => mockSecureStore.plugin),
}))

import {
  AndroidKeystoreStorage,
  SimulationStorage,
  createCredentialStorage,
} from '../services/credentialStorage'

describe('SimulationStorage', () => {
  let storage: SimulationStorage

  beforeEach(() => {
    localStorage.clear()
    sessionStorage.clear()
    storage = new SimulationStorage()
  })

  it('isProvisioned returns false when no credentials exist', async () => {
    expect(await storage.isProvisioned()).toBe(false)
  })

  it('save stores credentials and isProvisioned returns true', async () => {
    await storage.save({
      deviceId: 'test-device-001',
      apiKey: 'test-api-key',
      siteId: 'site-001',
      deviceName: 'Test Device',
      deviceType: 'pos_terminal',
      deviceOs: 'linux',
    })
    expect(await storage.isProvisioned()).toBe(true)
    expect(await storage.getDeviceId()).toBe('test-device-001')
    expect(await storage.getApiKey()).toBe('test-api-key')
  })

  it('save stores optional metadata fields', async () => {
    await storage.save({
      deviceId: 'd1',
      apiKey: 'k1',
      siteId: 's1',
      deviceName: 'My POS',
      deviceType: 'pos_terminal',
      deviceOs: 'windows',
      enrollmentMethod: 'self-enrolled',
    })
    expect(await storage.getMetadata('site_id')).toBe('s1')
    expect(await storage.getMetadata('device_name')).toBe('My POS')
    expect(await storage.getMetadata('device_type')).toBe('pos_terminal')
    expect(await storage.getMetadata('device_os')).toBe('windows')
    expect(await storage.getMetadata('enrollment_method')).toBe('self-enrolled')
  })

  it('save stores empty strings for missing optional fields', async () => {
    await storage.save({ deviceId: 'd2', apiKey: 'k2' })
    expect(await storage.getMetadata('device_name')).toBe('')
    expect(await storage.getMetadata('device_type')).toBe('')
    expect(await storage.getMetadata('device_os')).toBe('')
  })

  it('getDeviceId returns null when not provisioned', async () => {
    expect(await storage.getDeviceId()).toBeNull()
  })

  it('getApiKey returns null when not provisioned', async () => {
    expect(await storage.getApiKey()).toBeNull()
  })

  it('getMetadata returns null for unknown key', async () => {
    expect(await storage.getMetadata('nonexistent')).toBeNull()
  })

  it('clear removes all credentials', async () => {
    await storage.save({ deviceId: 'd3', apiKey: 'k3' })
    expect(await storage.isProvisioned()).toBe(true)
    await storage.clear()
    expect(await storage.isProvisioned()).toBe(false)
    expect(await storage.getDeviceId()).toBeNull()
    expect(await storage.getApiKey()).toBeNull()
  })

  it('clear does not affect unrelated localStorage keys', async () => {
    localStorage.setItem('other_key', 'keep-me')
    await storage.save({ deviceId: 'd4', apiKey: 'k4' })
    await storage.clear()
    expect(localStorage.getItem('other_key')).toBe('keep-me')
  })

  it('api key is stored in sessionStorage (cleared on tab close)', async () => {
    await storage.save({ deviceId: 'd5', apiKey: 'secret-key' })
    expect(sessionStorage.getItem('homepot_api_key')).toBe('secret-key')
    expect(localStorage.getItem('homepot_device_id')).toBe('d5')
  })

  it('multiple saves overwrite previous values', async () => {
    await storage.save({ deviceId: 'first', apiKey: 'key-a' })
    await storage.save({ deviceId: 'second', apiKey: 'key-b' })
    expect(await storage.getDeviceId()).toBe('second')
    expect(await storage.getApiKey()).toBe('key-b')
  })

  it('handles concurrent saves gracefully', async () => {
    const promises = Array.from({ length: 10 }, (_, i) =>
      storage.save({ deviceId: `d${i}`, apiKey: `k${i}` }),
    )
    await Promise.all(promises)
    const deviceId = await storage.getDeviceId()
    const apiKey = await storage.getApiKey()
    expect(deviceId).toMatch(/^d\d$/)
    expect(apiKey).toMatch(/^k\d$/)
  })
})

describe('AndroidKeystoreStorage', () => {
  let storage: AndroidKeystoreStorage

  beforeEach(() => {
    mockSecureStore.values.clear()
    vi.clearAllMocks()
    storage = new AndroidKeystoreStorage()
  })

  it('persists credentials and metadata through secure native storage', async () => {
    await storage.save({
      deviceId: 'android-1',
      apiKey: 'android-key',
      siteId: 'site-1',
      deviceName: 'Android POS',
      deviceType: 'pos',
      deviceOs: 'Android 14',
      enrollmentMethod: 'self-enrolled',
      backendUrl: 'https://homepot.cabera.com',
    })
    expect(await storage.isProvisioned()).toBe(true)
    expect(await storage.getDeviceId()).toBe('android-1')
    expect(await storage.getApiKey()).toBe('android-key')
    expect(await storage.getMetadata('site_id')).toBe('site-1')
    expect(await storage.getMetadata('device_os')).toBe('Android 14')
    expect(mockSecureStore.plugin.secureSetMany).toHaveBeenCalledWith({
      values: expect.objectContaining({
        homepot_device_id: 'android-1',
        homepot_api_key: 'android-key',
      }),
    })
  })

  it('returns null when no credentials are stored', async () => {
    expect(await storage.isProvisioned()).toBe(false)
    expect(await storage.getApiKey()).toBeNull()
    expect(await storage.getMetadata('device_name')).toBeNull()
  })

  it('clears homepot keys but preserves unrelated secure values', async () => {
    await storage.save({ deviceId: 'android-2', apiKey: 'key-2' })
    mockSecureStore.values.set('unrelated', 'keep-me')
    await storage.clear()
    expect(await storage.isProvisioned()).toBe(false)
    expect(await storage.getApiKey()).toBeNull()
    expect(mockSecureStore.values.get('unrelated')).toBe('keep-me')
  })
})

describe('createCredentialStorage on Capacitor Android', () => {
  it('selects AndroidKeystoreStorage on native Android', () => {
    mockCapacitor.native = true
    mockCapacitor.platform = 'android'
    expect(createCredentialStorage()).toBeInstanceOf(AndroidKeystoreStorage)
    mockCapacitor.native = false
    mockCapacitor.platform = 'web'
  })
})

describe('createCredentialStorage platform selection', () => {
  const originalUserAgent = navigator.userAgent

  afterEach(() => {
    vi.unstubAllGlobals()
    delete (window as unknown as { electronAPI?: unknown }).electronAPI
    Object.defineProperty(navigator, 'userAgent', {
      value: originalUserAgent,
      configurable: true,
    })
    vi.restoreAllMocks()
  })

  it('selects ElectronStorage and maps credentials through IPC', async () => {
    const api = {
      save: vi.fn().mockResolvedValue(undefined),
      get: vi.fn(),
      clear: vi.fn().mockResolvedValue(undefined),
      isProvisioned: vi.fn().mockResolvedValue(true),
    }
    ;(window as unknown as { electronAPI: unknown }).electronAPI = {
      credentials: api,
    }

    const storage = createCredentialStorage()
    expect(storage.constructor.name).toBe('ElectronStorage')

    await storage.save({
      deviceId: 'electron-device',
      apiKey: 'electron-key',
      siteId: 'site-1',
      deviceName: 'Electron POS',
      deviceType: 'pos_terminal',
      deviceOs: 'Windows 11',
      enrollmentMethod: 'self-enrolled',
      backendUrl: 'https://homepot.example',
    })
    expect(api.save).toHaveBeenCalledWith({
      device_id: 'electron-device',
      api_key: 'electron-key',
      site_id: 'site-1',
      device_name: 'Electron POS',
      device_type: 'pos_terminal',
      device_os: 'Windows 11',
      enrollment_method: 'self-enrolled',
      backend_url: 'https://homepot.example',
    })

    await storage.save({ deviceId: 'minimal', apiKey: 'minimal-key' })
    expect(api.save).toHaveBeenLastCalledWith({
      device_id: 'minimal',
      api_key: 'minimal-key',
    })

    api.get
      .mockResolvedValueOnce('stored-key')
      .mockResolvedValueOnce('stored-device')
      .mockResolvedValueOnce('stored-metadata')
    expect(await storage.getApiKey()).toBe('stored-key')
    expect(await storage.getDeviceId()).toBe('stored-device')
    expect(await storage.getMetadata('site_id')).toBe('stored-metadata')

    await storage.clear()
    expect(api.clear).toHaveBeenCalledTimes(1)
    expect(await storage.isProvisioned()).toBe(true)
  })

  it('selects SimulationStorage for Android and desktop browsers', () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    Object.defineProperty(navigator, 'userAgent', {
      value: 'Mozilla/5.0 (Linux; Android 14) Mobile Safari/537.36',
      configurable: true,
    })
    expect(createCredentialStorage()).toBeInstanceOf(SimulationStorage)
    expect(warnSpy).toHaveBeenCalledWith(
      expect.stringContaining('Android browser mode uses SimulationStorage'),
    )

    Object.defineProperty(navigator, 'userAgent', {
      value: 'Mozilla/5.0 (X11; Linux x86_64)',
      configurable: true,
    })
    expect(createCredentialStorage()).toBeInstanceOf(SimulationStorage)
  })

  it('uses OS platform selection when there is no browser window', () => {
    vi.stubGlobal('window', undefined)
    vi.stubGlobal('document', undefined)

    const storage = createCredentialStorage()
    if (process.platform === 'linux' || process.platform === 'win32') {
      expect(storage.constructor.name).toBe('LinuxFileStorage')
    } else {
      expect(storage).toBeInstanceOf(SimulationStorage)
    }
  })
})

describe('LinuxFileStorage', () => {
  let tempHome = ''

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    if (tempHome) {
      fs.rmSync(tempHome, { recursive: true, force: true })
      tempHome = ''
    }
  })

  it('persists credentials to the home directory file and clears them', async () => {
    tempHome = fs.mkdtempSync(path.join(os.tmpdir(), 'homepot-cred-'))
    vi.spyOn(os, 'homedir').mockReturnValue(tempHome)
    vi.spyOn(os, 'platform').mockReturnValue('linux')
    vi.stubGlobal('window', undefined)
    vi.stubGlobal('document', undefined)

    const storage = createCredentialStorage()
    expect(storage.constructor.name).toBe('LinuxFileStorage')

    await storage.save({
      deviceId: 'linux-device',
      apiKey: 'linux-key',
      siteId: 'site-1',
      deviceName: 'Linux POS',
      deviceType: 'pos_terminal',
      deviceOs: 'Linux',
      enrollmentMethod: 'self-enrolled',
      backendUrl: 'https://homepot.example',
    })

    const credentialsFile = path.join(tempHome, '.homepot', 'credentials')
    expect(JSON.parse(fs.readFileSync(credentialsFile, 'utf-8'))).toEqual({
      device_id: 'linux-device',
      api_key: 'linux-key',
      site_id: 'site-1',
      device_name: 'Linux POS',
      device_type: 'pos_terminal',
      device_os: 'Linux',
      enrollment_method: 'self-enrolled',
      backend_url: 'https://homepot.example',
    })
    expect(await storage.isProvisioned()).toBe(true)
    expect(await storage.getDeviceId()).toBe('linux-device')
    expect(await storage.getApiKey()).toBe('linux-key')
    expect(await storage.getMetadata('site_id')).toBe('site-1')
    expect(await storage.getMetadata('missing')).toBeNull()

    await storage.clear()
    expect(fs.existsSync(credentialsFile)).toBe(false)
    expect(await storage.isProvisioned()).toBe(false)
  })
})
