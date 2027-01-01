import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const mocks = vi.hoisted(() => ({
  app: {
    getVersion: vi.fn(() => '0.3.66'),
    isPackaged: true,
    getLoginItemSettings: vi.fn(() => ({ openAtLogin: true })),
  },
  ipcHandlers: new Map<string, (...args: unknown[]) => unknown>(),
  credentialsFile: '',
  agentDir: '',
  recordAppEvent: vi.fn(),
  readAppLog: vi.fn(),
  writeCredentialsFile: vi.fn(),
  readCredentialsFile: vi.fn(),
  getOrCreateDeviceIdentity: vi.fn(),
  ensureCredentialsDir: vi.fn(),
  removeDeviceLogs: vi.fn(),
  cleanupEmulator: vi.fn(),
  getEmulatorStatus: vi.fn(),
  startEmulator: vi.fn(),
  stopEmulator: vi.fn(),
  agentServiceInstalled: vi.fn(),
  agentServiceRunning: vi.fn(),
  ensureAgentService: vi.fn(),
  removeAgentService: vi.fn(),
  startServiceCommandExecutor: vi.fn(),
  getAgentProcessPid: vi.fn(),
  getAgentLocalHealth: vi.fn(),
  isAgentChildRunning: vi.fn(),
  killAgent: vi.fn(),
  resetAgentCrashLoop: vi.fn(),
  startAgentProcess: vi.fn(),
  writeAgentConfig: vi.fn(),
  deprovisionManagedElevation: vi.fn(),
  elevationSupported: vi.fn(),
  installManagedElevation: vi.fn(),
  managedElevationStatus: vi.fn(),
  getUpdateSnapshot: vi.fn(),
  performUpdateCheck: vi.fn(),
  runOneShotUpdate: vi.fn(),
}))

vi.mock('electron', () => ({
  app: mocks.app,
  ipcMain: {
    handle: (channel: string, handler: (...args: unknown[]) => unknown) => {
      mocks.ipcHandlers.set(channel, handler)
    },
  },
}))

vi.mock('../../electron/appLog', () => ({
  MAX_APP_LOG_ENTRIES: 2,
  readAppLog: (...args: unknown[]) => mocks.readAppLog(...args),
  recordAppEvent: (...args: unknown[]) => mocks.recordAppEvent(...args),
}))

vi.mock('../../electron/credentials', () => ({
  get CREDENTIALS_FILE() {
    return mocks.credentialsFile
  },
  get AGENT_DIR() {
    return mocks.agentDir
  },
  ensureCredentialsDir: (...args: unknown[]) => mocks.ensureCredentialsDir(...args),
  readCredentialsFile: (...args: unknown[]) => mocks.readCredentialsFile(...args),
  writeCredentialsFile: (...args: unknown[]) => mocks.writeCredentialsFile(...args),
  getOrCreateDeviceIdentity: (...args: unknown[]) => mocks.getOrCreateDeviceIdentity(...args),
}))

vi.mock('../../electron/deviceLogs', () => ({
  removeDeviceLogs: (...args: unknown[]) => mocks.removeDeviceLogs(...args),
}))

vi.mock('../../electron/emulator', () => ({
  cleanupEmulator: (...args: unknown[]) => mocks.cleanupEmulator(...args),
  getEmulatorStatus: (...args: unknown[]) => mocks.getEmulatorStatus(...args),
  startEmulator: (...args: unknown[]) => mocks.startEmulator(...args),
  stopEmulator: (...args: unknown[]) => mocks.stopEmulator(...args),
}))

vi.mock('../../electron/agentService', () => ({
  agentServiceInstalled: (...args: unknown[]) => mocks.agentServiceInstalled(...args),
  agentServiceRunning: (...args: unknown[]) => mocks.agentServiceRunning(...args),
  ensureAgentService: (...args: unknown[]) => mocks.ensureAgentService(...args),
  removeAgentService: (...args: unknown[]) => mocks.removeAgentService(...args),
  startServiceCommandExecutor: (...args: unknown[]) => mocks.startServiceCommandExecutor(...args),
}))

vi.mock('../../electron/agentRuntime', () => ({
  getAgentProcessPid: (...args: unknown[]) => mocks.getAgentProcessPid(...args),
  getAgentLocalHealth: (...args: unknown[]) => mocks.getAgentLocalHealth(...args),
  isAgentChildRunning: (...args: unknown[]) => mocks.isAgentChildRunning(...args),
  killAgent: (...args: unknown[]) => mocks.killAgent(...args),
  resetAgentCrashLoop: (...args: unknown[]) => mocks.resetAgentCrashLoop(...args),
  startAgentProcess: (...args: unknown[]) => mocks.startAgentProcess(...args),
  writeAgentConfig: (...args: unknown[]) => mocks.writeAgentConfig(...args),
}))

vi.mock('../../electron/managedElevation', () => ({
  deprovisionManagedElevation: (...args: unknown[]) => mocks.deprovisionManagedElevation(...args),
  elevationSupported: (...args: unknown[]) => mocks.elevationSupported(...args),
  installManagedElevation: (...args: unknown[]) => mocks.installManagedElevation(...args),
  managedElevationStatus: (...args: unknown[]) => mocks.managedElevationStatus(...args),
}))

vi.mock('../../electron/updater', () => ({
  getUpdateSnapshot: (...args: unknown[]) => mocks.getUpdateSnapshot(...args),
  performUpdateCheck: (...args: unknown[]) => mocks.performUpdateCheck(...args),
  runOneShotUpdate: (...args: unknown[]) => mocks.runOneShotUpdate(...args),
}))

import { registerIpcHandlers } from '../../electron/ipcHandlers'

interface AutoStartDeps {
  linuxAutostartEnv: ReturnType<typeof vi.fn>
  linuxAutostartSupported: ReturnType<typeof vi.fn>
  isLinuxAutostartEnabled: ReturnType<typeof vi.fn>
  macLaunchAgentEnv: ReturnType<typeof vi.fn>
  macLaunchAgentSupported: ReturnType<typeof vi.fn>
  isMacLaunchAgentEnabled: ReturnType<typeof vi.fn>
  desktopLoginItemOptions: ReturnType<typeof vi.fn>
  setLaunchAtLogin: ReturnType<typeof vi.fn>
  recordLaunchAtLoginPreference: ReturnType<typeof vi.fn>
}

const originalPlatform = process.platform
let tempDir = ''
let deps: AutoStartDeps

function setPlatform(platform: NodeJS.Platform): void {
  Object.defineProperty(process, 'platform', { value: platform, configurable: true })
}

function handler(channel: string): (...args: unknown[]) => unknown {
  const fn = mocks.ipcHandlers.get(channel)
  if (!fn) throw new Error(`No IPC handler registered for ${channel}`)
  return fn
}

async function invoke(channel: string, ...args: unknown[]): Promise<unknown> {
  return await handler(channel)({}, ...args)
}

const SKIPPED_MOCK_KEYS = new Set(['ipcHandlers', 'app'])

function shouldResetMockKey(key: string): boolean {
  return !SKIPPED_MOCK_KEYS.has(key) && !key.endsWith('File') && !key.endsWith('Dir')
}

function resetMockValue(value: unknown): void {
  if (typeof value === 'function' && 'mockReset' in value) {
    ;(value as ReturnType<typeof vi.fn>).mockReset()
  }
}

function resetTestMocks(): void {
  for (const key of Object.keys(mocks)) {
    if (shouldResetMockKey(key)) resetMockValue(mocks[key as keyof typeof mocks])
  }
  for (const fn of Object.values(mocks.app)) resetMockValue(fn)
}

function createAutoStartDeps(): AutoStartDeps {
  return {
    linuxAutostartEnv: vi.fn(() => ({ home: '/home/test' })),
    linuxAutostartSupported: vi.fn(() => true),
    isLinuxAutostartEnabled: vi.fn(() => true),
    macLaunchAgentEnv: vi.fn(() => ({ home: '/Users/test' })),
    macLaunchAgentSupported: vi.fn(() => false),
    isMacLaunchAgentEnabled: vi.fn(() => true),
    desktopLoginItemOptions: vi.fn(() => undefined),
    setLaunchAtLogin: vi.fn(() => true),
    recordLaunchAtLoginPreference: vi.fn(),
  }
}

beforeEach(() => {
  tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'homepot-ipc-'))
  mocks.credentialsFile = path.join(tempDir, 'credentials')
  mocks.agentDir = path.join(tempDir, 'agent')
  setPlatform(originalPlatform)

  mocks.ipcHandlers.clear()
  resetTestMocks()
  mocks.app.getVersion.mockReturnValue('0.3.66')
  mocks.app.isPackaged = true
  mocks.app.getLoginItemSettings.mockReturnValue({ openAtLogin: true })

  deps = createAutoStartDeps()
  registerIpcHandlers(deps as unknown as Parameters<typeof registerIpcHandlers>[0])
})

afterEach(() => {
  setPlatform(originalPlatform)
  fs.rmSync(tempDir, { recursive: true, force: true })
})

describe('credentials, identity, version, and device DNA IPC handlers', () => {
  it('wires credential save/get/clear and provisioning checks', async () => {
    expect(await invoke('credentials:save', { device_id: 'dev-1' })).toBe(true)
    expect(mocks.writeCredentialsFile).toHaveBeenCalledWith({ device_id: 'dev-1' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'setup',
      'Device setup completed successfully',
    )

    mocks.readCredentialsFile.mockReturnValue({ device_id: 'dev-1', api_key: 'key' })
    expect(await invoke('credentials:getAll')).toEqual({
      device_id: 'dev-1',
      api_key: 'key',
    })
    expect(await invoke('credentials:get', 'api_key')).toBe('key')
    expect(await invoke('credentials:get', 'missing')).toBeNull()
    expect(await invoke('credentials:isProvisioned')).toBe(true)

    mocks.readCredentialsFile.mockReturnValue({})
    expect(await invoke('credentials:isProvisioned')).toBe(false)

    fs.writeFileSync(mocks.credentialsFile, '{}')
    expect(await invoke('credentials:clear')).toBe(true)
    expect(fs.existsSync(mocks.credentialsFile)).toBe(false)
    expect(await invoke('credentials:clear')).toBe(true)
    expect(mocks.ensureCredentialsDir).toHaveBeenCalled()
  })

  it('returns device identity, app version, and network DNA', async () => {
    mocks.getOrCreateDeviceIdentity.mockReturnValue({
      deviceId: 'device-1',
      machineId: 'machine-1',
    })

    expect(await invoke('device:identity')).toEqual({
      deviceId: 'device-1',
      machineId: 'machine-1',
    })
    expect(await invoke('app:getVersion')).toBe('0.3.66')

    const dna = (await invoke('device:dna')) as Record<string, unknown>
    expect(dna.hostname).toBe(os.hostname())
    expect(dna.platform).toBe(os.platform())
    expect(dna.release).toBe(os.release())
    expect(dna.mac).toMatch(/^[0-9a-f:]{17}$|^00:00:00:00:00:00$/)
    expect(typeof dna.ip).toBe('string')
  })
})

describe('launch-at-login IPC handlers', () => {
  it('uses Electron login item settings outside Linux', async () => {
    setPlatform('darwin')
    mocks.app.isPackaged = true
    mocks.app.getLoginItemSettings.mockReturnValue({ openAtLogin: true })

    expect(await invoke('app:getLoginItemSettings')).toEqual({
      enabled: true,
      supported: true,
    })

    mocks.app.getLoginItemSettings.mockImplementationOnce(() => {
      throw new Error('unsupported')
    })
    expect(await invoke('app:getLoginItemSettings')).toEqual({
      enabled: false,
      supported: false,
    })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'settings',
      'Failed to read launch-at-login setting: Error: unsupported',
    )

    deps.setLaunchAtLogin.mockReturnValue(true)
    expect(await invoke('app:setLoginItemSettings', true)).toEqual({
      enabled: true,
      ok: true,
    })
    expect(deps.setLaunchAtLogin).toHaveBeenCalledWith(true)
    expect(deps.recordLaunchAtLoginPreference).toHaveBeenLastCalledWith(true)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'settings',
      'Launch at login enabled',
    )

    expect(await invoke('app:setLoginItemSettings', false)).toEqual({
      enabled: false,
      ok: true,
    })
    expect(deps.recordLaunchAtLoginPreference).toHaveBeenLastCalledWith(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'settings',
      'Launch at login disabled',
    )

    deps.setLaunchAtLogin.mockReturnValueOnce(false)
    await invoke('app:setLoginItemSettings', false)
    expect(deps.recordLaunchAtLoginPreference).toHaveBeenCalledTimes(2)
  })

  it('passes Windows packaged login item options through when reading state', async () => {
    setPlatform('win32')
    const options = { path: 'C:\\Program Files\\HOMEPOT Agent\\HOMEPOT Agent.exe', args: ['--hidden'] }
    deps.desktopLoginItemOptions.mockReturnValue(options)
    mocks.app.getLoginItemSettings.mockReturnValue({ openAtLogin: true })

    expect(await invoke('app:getLoginItemSettings')).toEqual({
      enabled: true,
      supported: true,
    })
    expect(mocks.app.getLoginItemSettings).toHaveBeenCalledWith(options)
  })

  it('uses the macOS LaunchAgent dependency on macOS', async () => {
    setPlatform('darwin')
    deps.macLaunchAgentSupported.mockReturnValue(true)
    deps.isMacLaunchAgentEnabled.mockReturnValue(true)

    expect(await invoke('app:getLoginItemSettings')).toEqual({
      enabled: true,
      supported: true,
    })
    expect(deps.macLaunchAgentEnv).toHaveBeenCalled()

    deps.setLaunchAtLogin.mockReturnValue(true)
    expect(await invoke('app:setLoginItemSettings', true)).toEqual({
      enabled: true,
      ok: true,
    })
    deps.isMacLaunchAgentEnabled.mockReturnValue(false)
    expect(await invoke('app:setLoginItemSettings', false)).toEqual({
      enabled: false,
      ok: true,
    })
  })

  it('uses the Linux autostart dependency on Linux', async () => {
    setPlatform('linux')
    deps.linuxAutostartSupported.mockReturnValue(true)
    deps.isLinuxAutostartEnabled.mockReturnValue(true)

    expect(await invoke('app:getLoginItemSettings')).toEqual({
      enabled: true,
      supported: true,
    })
    expect(deps.linuxAutostartEnv).toHaveBeenCalled()

    deps.linuxAutostartSupported.mockReturnValue(false)
    expect(await invoke('app:getLoginItemSettings')).toEqual({
      enabled: false,
      supported: false,
    })

    deps.linuxAutostartSupported.mockReturnValue(true)
    deps.setLaunchAtLogin.mockReturnValue(true)
    deps.isLinuxAutostartEnabled.mockReturnValue(true)
    expect(await invoke('app:setLoginItemSettings', true)).toEqual({
      enabled: true,
      ok: true,
    })

    deps.linuxAutostartSupported.mockReturnValue(false)
    expect(await invoke('app:setLoginItemSettings', true)).toEqual({
      enabled: false,
      ok: true,
    })
  })
})

describe('update and log IPC handlers', () => {
  it('forwards update checks and returns the update snapshot', async () => {
    mocks.performUpdateCheck.mockResolvedValue({ status: 'checking' })
    mocks.runOneShotUpdate.mockResolvedValue({ status: 'downloaded' })
    const snapshot = { state: { kind: 'idle' }, currentVersion: '0.3.66' }
    mocks.getUpdateSnapshot.mockReturnValue(snapshot)

    expect(await invoke('app:checkForUpdates')).toEqual({ status: 'checking' })
    expect(await invoke('app:updateNow')).toEqual({ status: 'downloaded' })
    expect(await invoke('app:getUpdateState')).toEqual(snapshot)
  })

  it('caps and reverses recent log entries', async () => {
    const logs = [{ id: 1 }, { id: 2 }, { id: 3 }]
    mocks.readAppLog.mockReturnValue(logs)

    expect(await invoke('app:getRecentLogs')).toEqual([{ id: 3 }, { id: 2 }])
    expect(await invoke('app:getRecentLogs', 1)).toEqual([{ id: 3 }])
    expect(await invoke('app:getRecentLogs', 99)).toEqual([{ id: 3 }, { id: 2 }])
    expect(await invoke('app:getRecentLogs', 'bad')).toEqual([{ id: 3 }, { id: 2 }])
  })
})

describe('emulator IPC handlers', () => {
  it('starts, stops, cleans up, and reports emulator status', async () => {
    const config = {
      emulatorType: 'linux_pos',
      backendUrl: 'http://localhost:8000',
      siteId: 'site-1',
      bootstrapKey: 'key',
      deviceName: 'POS-1',
    }
    mocks.startEmulator.mockResolvedValue({ deviceId: 'dev-1', apiKey: 'api' })
    mocks.stopEmulator.mockReturnValue(true)
    mocks.cleanupEmulator.mockReturnValue(3)
    mocks.getEmulatorStatus.mockReturnValue({
      running: true,
      pid: 42,
      deviceId: 'dev-1',
    })

    expect(await invoke('emulator:start', config)).toEqual({
      deviceId: 'dev-1',
      apiKey: 'api',
    })
    expect(mocks.startEmulator).toHaveBeenCalledWith(config)
    expect(await invoke('emulator:stop')).toBe(true)
    expect(await invoke('emulator:cleanup')).toBe(3)
    expect(await invoke('emulator:status')).toEqual({
      running: true,
      pid: 42,
      deviceId: 'dev-1',
    })
  })
})

describe('agent IPC handlers', () => {
  it('restarts the agent, reports service/child status, and respects service stop rules', async () => {
    mocks.startAgentProcess.mockReturnValue(true)
    expect(await invoke('agent:start')).toEqual({ started: true })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Starting on-device agent',
    )
    expect(mocks.killAgent).toHaveBeenCalledTimes(1)
    expect(mocks.resetAgentCrashLoop).toHaveBeenCalledTimes(1)
    expect(mocks.startAgentProcess).toHaveBeenCalledTimes(1)

    mocks.agentServiceRunning.mockReturnValue(false)
    mocks.isAgentChildRunning.mockReturnValue(true)
    mocks.getAgentProcessPid.mockReturnValue(123)
    mocks.getAgentLocalHealth.mockReturnValue({
      status: 'healthy',
      healthy: true,
      lastHeartbeatAt: '2026-12-28T00:00:00.000Z',
      pid: 123,
    })
    expect(await invoke('agent:status')).toEqual({
      running: true,
      pid: 123,
      mode: 'child',
      localHealth: 'healthy',
      healthy: true,
      lastHeartbeatAt: '2026-12-28T00:00:00.000Z',
    })

    mocks.agentServiceRunning.mockReturnValue(true)
    expect(await invoke('agent:status')).toEqual({
      running: true,
      pid: 123,
      mode: 'service',
      localHealth: 'healthy',
      healthy: true,
      lastHeartbeatAt: null,
    })
    expect(await invoke('agent:stop')).toBe(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'The agent is run by the HomepotAgent service; stop the service to stop the agent',
    )

    mocks.agentServiceRunning.mockReturnValue(false)
    mocks.isAgentChildRunning.mockReturnValue(false)
    mocks.getAgentLocalHealth.mockReturnValue({
      status: 'stopped',
      healthy: false,
      lastHeartbeatAt: null,
      pid: null,
    })
    expect(await invoke('agent:status')).toEqual({
      running: false,
      pid: 123,
      mode: 'child',
      localHealth: 'stopped',
      healthy: false,
      lastHeartbeatAt: null,
    })
    expect(await invoke('agent:stop')).toBe(true)
    expect(mocks.killAgent).toHaveBeenCalledTimes(2)
  })

  it('cleans up the service, agent directory, and logs', async () => {
    mocks.agentServiceInstalled.mockReturnValue(true)
    mocks.removeAgentService.mockResolvedValue(true)
    fs.mkdirSync(mocks.agentDir, { recursive: true })
    fs.writeFileSync(path.join(mocks.agentDir, 'agent-config.json'), '{}')
    mocks.removeDeviceLogs.mockReturnValue(2)

    expect(await invoke('agent:cleanup')).toBe(4)
    expect(mocks.removeAgentService).toHaveBeenCalledTimes(1)
    expect(fs.existsSync(mocks.agentDir)).toBe(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Cleaned up persisted agent files after unpair',
    )

    mocks.recordAppEvent.mockClear()
    mocks.agentServiceInstalled.mockReturnValue(false)
    mocks.removeDeviceLogs.mockReturnValue(0)
    expect(await invoke('agent:cleanup')).toBe(0)
    expect(mocks.recordAppEvent).not.toHaveBeenCalled()
  })
})

describe('elevation IPC handlers', () => {
  it('returns support, status, and install results', async () => {
    mocks.elevationSupported.mockReturnValue(true)
    mocks.managedElevationStatus.mockReturnValue({ supported: true, provisioned: true })
    mocks.installManagedElevation.mockResolvedValue({ installed: true, reason: null })
    mocks.ensureAgentService.mockResolvedValue({ installed: false, reason: null })

    expect(await invoke('elevation:supported')).toBe(true)
    expect(await invoke('elevation:status')).toEqual({
      supported: true,
      provisioned: true,
    })
    expect(await invoke('elevation:install')).toEqual({
      installed: true,
      reason: null,
    })
    expect(mocks.killAgent).not.toHaveBeenCalled()
  })

  it('starts the boot service and hands the running agent over after Manage is granted', async () => {
    mocks.installManagedElevation.mockResolvedValue({ installed: true, reason: null })
    mocks.ensureAgentService.mockResolvedValue({ installed: true, reason: null })
    mocks.agentServiceRunning.mockReturnValue(true)

    await invoke('elevation:install')
    expect(mocks.ensureAgentService).toHaveBeenCalledTimes(1)
    expect(mocks.killAgent).toHaveBeenCalledTimes(1)
    expect(mocks.writeAgentConfig).toHaveBeenCalledWith({ serviceMode: true })
    expect(mocks.startServiceCommandExecutor).toHaveBeenCalledTimes(1)

    mocks.killAgent.mockClear()
    mocks.startServiceCommandExecutor.mockClear()
    mocks.ensureAgentService.mockResolvedValue({ installed: false, reason: 'failed' })
    await invoke('elevation:install')
    expect(mocks.killAgent).not.toHaveBeenCalled()
    expect(mocks.startServiceCommandExecutor).not.toHaveBeenCalled()
  })

  it('deprovisions elevation and resumes the unprivileged agent for real devices', async () => {
    mocks.removeAgentService.mockResolvedValue(true)
    mocks.deprovisionManagedElevation.mockResolvedValue({
      deprovisioned: true,
      reason: null,
    })
    mocks.readCredentialsFile.mockReturnValue({
      device_id: 'dev-1',
      api_key: 'key',
      enrollment_method: 'self-enrolled',
    })

    expect(await invoke('elevation:deprovision')).toEqual({
      deprovisioned: true,
      reason: null,
    })
    expect(mocks.removeAgentService).toHaveBeenCalledTimes(1)
    expect(mocks.resetAgentCrashLoop).toHaveBeenCalledTimes(1)
    expect(mocks.startAgentProcess).toHaveBeenCalledTimes(1)
  })

  it('removes the service before elevation teardown and resumes the child last', async () => {
    const order: string[] = []
    mocks.removeAgentService.mockImplementation(async () => {
      order.push('remove-service')
      return true
    })
    mocks.deprovisionManagedElevation.mockImplementation(async () => {
      order.push('deprovision-elevation')
      return { deprovisioned: true, reason: null }
    })
    mocks.readCredentialsFile.mockReturnValue({
      device_id: 'dev-1',
      api_key: 'key',
      enrollment_method: 'self-enrolled',
    })
    mocks.startAgentProcess.mockImplementation(() => {
      order.push('start-child')
      return true
    })

    await invoke('elevation:deprovision')

    expect(order).toEqual(['remove-service', 'deprovision-elevation', 'start-child'])
  })

  it('does not restart the child agent for emulated or unprovisioned devices', async () => {
    mocks.removeAgentService.mockResolvedValue(false)
    mocks.deprovisionManagedElevation.mockResolvedValue({
      deprovisioned: true,
      reason: null,
    })
    mocks.readCredentialsFile.mockReturnValue({
      device_id: 'dev-1',
      api_key: 'key',
      enrollment_method: 'emulated',
    })

    await invoke('elevation:deprovision')
    expect(mocks.startAgentProcess).not.toHaveBeenCalled()

    mocks.readCredentialsFile.mockReturnValue({})
    await invoke('elevation:deprovision')
    expect(mocks.startAgentProcess).not.toHaveBeenCalled()
  })
})
