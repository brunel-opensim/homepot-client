import { describe, it, expect, vi, afterEach } from 'vitest'

type AnyFn = (...args: unknown[]) => unknown
type ExposedApi = {
  credentials: Record<string, AnyFn>
  device: Record<string, AnyFn> & { onUnpaired: (callback: () => void) => () => void }
  app: Record<string, AnyFn> & {
    prefill: Record<string, string>
    onNavigate: (callback: (path: string) => void) => () => void
  }
  updates: Record<string, AnyFn> & {
    onStatus: (callback: (payload: unknown) => void) => () => void
  }
  emulator: Record<string, AnyFn>
  agent: Record<string, AnyFn>
  elevation: Record<string, AnyFn>
}

const mocks = vi.hoisted(() => ({
  exposed: null as ExposedApi | null,
  exposeInMainWorld: vi.fn((_name: string, api: ExposedApi) => {
    mocks.exposed = api
  }),
  invoke: vi.fn((...args: unknown[]) => Promise.resolve(args)),
  on: vi.fn(),
  removeListener: vi.fn(),
}))

vi.mock('electron', () => ({
  contextBridge: {
    exposeInMainWorld: (...args: Parameters<typeof mocks.exposeInMainWorld>) =>
      mocks.exposeInMainWorld(...args),
  },
  ipcRenderer: {
    invoke: (...args: unknown[]) => mocks.invoke(...args),
    on: (...args: unknown[]) => mocks.on(...args),
    removeListener: (...args: unknown[]) => mocks.removeListener(...args),
  },
}))

afterEach(() => {
  vi.unstubAllEnvs()
})

describe('preload bridge', () => {
  it('exposes prefill values and maps every API group to IPC channels', async () => {
    vi.stubEnv('HOMEPOT_PREFILL_SITE_ID', 'site-1')
    vi.stubEnv('HOMEPOT_PREFILL_BOOTSTRAP_KEY', 'key-1')
    vi.stubEnv('HOMEPOT_PREFILL_DEVICE_NAME', 'POS-1')
    vi.stubEnv('HOMEPOT_PREFILL_DEVICE_TYPE', 'pos')
    vi.stubEnv('HOMEPOT_PREFILL_OS_DETAILS', 'linux')
    await import('../../electron/preload')

    expect(mocks.exposeInMainWorld).toHaveBeenCalledWith('electronAPI', expect.any(Object))
    const api = mocks.exposed!
    expect(api.app.prefill).toEqual({
      siteId: 'site-1',
      bootstrapKey: 'key-1',
      deviceName: 'POS-1',
      deviceType: 'pos',
      osDetails: 'linux',
    })

    await api.credentials.save({ device_id: 'dev-1' })
    await api.credentials.getAll()
    await api.credentials.get('api_key')
    await api.credentials.clear()
    await api.credentials.isProvisioned()
    expect(mocks.invoke).toHaveBeenCalledWith('credentials:save', { device_id: 'dev-1' })
    expect(mocks.invoke).toHaveBeenCalledWith('credentials:get', 'api_key')
    expect(mocks.invoke).toHaveBeenCalledWith('credentials:clear')
    expect(mocks.invoke).toHaveBeenCalledWith('credentials:isProvisioned')

    await api.device.identity()
    await api.device.dna()
    await api.app.getVersion()
    await api.app.getRecentLogs()
    await api.app.getRecentLogs(5)
    await api.app.checkForUpdates()
    await api.app.updateNow()
    await api.app.getUpdateState()
    await api.app.getLoginItemSettings()
    await api.app.setLoginItemSettings(true)
    expect(mocks.invoke).toHaveBeenCalledWith('device:identity')
    expect(mocks.invoke).toHaveBeenCalledWith('device:dna')
    expect(mocks.invoke).toHaveBeenCalledWith('app:getRecentLogs', 15)
    expect(mocks.invoke).toHaveBeenCalledWith('app:getRecentLogs', 5)
    expect(mocks.invoke).toHaveBeenCalledWith('app:setLoginItemSettings', true)

    await api.emulator.start({
      emulatorType: 'linux_pos',
      backendUrl: 'x',
      siteId: 's',
      bootstrapKey: 'b',
      deviceName: 'd',
    })
    await api.emulator.stop()
    await api.emulator.status()
    await api.emulator.cleanup()
    await api.agent.start()
    await api.agent.status()
    await api.agent.stop()
    await api.agent.cleanup()
    await api.elevation.supported()
    await api.elevation.status()
    await api.elevation.install()
    await api.elevation.deprovision()
    expect(mocks.invoke).toHaveBeenCalledWith(
      'emulator:start',
      expect.objectContaining({ emulatorType: 'linux_pos' }),
    )
    expect(mocks.invoke).toHaveBeenCalledWith('agent:cleanup')
    expect(mocks.invoke).toHaveBeenCalledWith('elevation:deprovision')
  })

  it('wires listener registration and cleanup for unpair, navigation, and update events', () => {
    const api = mocks.exposed!
    const unpaired = vi.fn()
    const unsubscribeUnpaired = api.device.onUnpaired(unpaired)
    expect(mocks.on).toHaveBeenCalledWith('device:unpaired', expect.any(Function))
    const unpairedListener = mocks.on.mock.calls.find(
      ([channel]) => channel === 'device:unpaired',
    )?.[1]
    unpairedListener()
    expect(unpaired).toHaveBeenCalledTimes(1)
    unsubscribeUnpaired()
    expect(mocks.removeListener).toHaveBeenCalledWith('device:unpaired', unpairedListener)

    const navigate = vi.fn()
    const unsubscribeNavigate = api.app.onNavigate(navigate)
    const navigateListener = mocks.on.mock.calls.find(
      ([channel]) => channel === 'app:navigate',
    )?.[1]
    navigateListener({}, '/settings')
    expect(navigate).toHaveBeenCalledWith('/settings')
    unsubscribeNavigate()
    expect(mocks.removeListener).toHaveBeenCalledWith('app:navigate', navigateListener)

    const updateStatus = vi.fn()
    const unsubscribeStatus = api.updates.onStatus(updateStatus)
    const statusListener = mocks.on.mock.calls.find(
      ([channel]) => channel === 'app:update:status',
    )?.[1]
    statusListener({}, { state: { kind: 'idle' } })
    expect(updateStatus).toHaveBeenCalledWith({ state: { kind: 'idle' } })
    unsubscribeStatus()
    expect(mocks.removeListener).toHaveBeenCalledWith('app:update:status', statusListener)
  })
})
