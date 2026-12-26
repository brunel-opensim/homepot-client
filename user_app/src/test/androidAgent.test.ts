import { describe, it, expect, vi, beforeEach } from 'vitest'

const mocks = vi.hoisted(() => ({
  native: false,
  platform: 'web',
  plugin: {
    status: vi.fn(),
    start: vi.fn(),
    stop: vi.fn(),
    cleanup: vi.fn(),
    checkAppUpdate: vi.fn(),
    startAppUpdate: vi.fn(),
    getRecentLogs: vi.fn(),
    recordAppEvent: vi.fn(),
    addListener: vi.fn(),
  },
}))

vi.mock('@capacitor/core', () => ({
  Capacitor: {
    isNativePlatform: () => mocks.native,
    getPlatform: () => mocks.platform,
  },
  registerPlugin: () => mocks.plugin,
}))

import { isAndroidNativeAgentAvailable } from '../services/androidAgentAvailability'
import { addAndroidAgentListener, recordAndroidAppEvent } from '../services/androidAgentEvents'
import {
  cleanupAndroidAgent,
  getAndroidAgentStatus,
  startAndroidAgent,
  stopAndroidAgent,
} from '../services/androidAgentLifecycle'
import {
  checkAndroidAppUpdate,
  getRecentAndroidLogs,
  startAndroidAppUpdate,
} from '../services/androidAgentUpdates'

beforeEach(() => {
  mocks.native = false
  mocks.platform = 'web'
  for (const fn of Object.values(mocks.plugin)) fn.mockReset()
})

describe('androidAgent bridge', () => {
  it('returns safe defaults outside the native Android shell', async () => {
    expect(isAndroidNativeAgentAvailable()).toBe(false)
    expect(await getAndroidAgentStatus()).toBeNull()
    expect(await startAndroidAgent()).toBeNull()
    expect(await stopAndroidAgent()).toBeNull()
    expect(await cleanupAndroidAgent()).toBeNull()
    expect(await checkAndroidAppUpdate()).toBeNull()
    expect(await startAndroidAppUpdate()).toBe(false)
    expect(await getRecentAndroidLogs()).toEqual([])
    await recordAndroidAppEvent('info', 'test', 'ignored')
    expect(await addAndroidAgentListener('event', vi.fn())).toBeNull()
    for (const fn of Object.values(mocks.plugin)) expect(fn).not.toHaveBeenCalled()

    mocks.native = true
    mocks.platform = 'ios'
    expect(isAndroidNativeAgentAvailable()).toBe(false)
  })

  it('delegates calls to the native plugin on Android', async () => {
    mocks.native = true
    mocks.platform = 'android'
    const status = { state: 'running', running: true }
    const updateCheck = { status: 'available', version: '0.4.0' }
    const logs = [{ id: 'log-1', message: 'started' }]
    const handle = { remove: vi.fn() }
    mocks.plugin.status.mockResolvedValue(status)
    mocks.plugin.start.mockResolvedValue(status)
    mocks.plugin.stop.mockResolvedValue(status)
    mocks.plugin.cleanup.mockResolvedValue(status)
    mocks.plugin.checkAppUpdate.mockResolvedValue(updateCheck)
    mocks.plugin.startAppUpdate
      .mockResolvedValueOnce({ started: true, mode: 'apk' })
      .mockResolvedValueOnce({ started: false, mode: 'apk' })
    mocks.plugin.getRecentLogs.mockResolvedValueOnce({ logs }).mockResolvedValueOnce({ logs: null })
    mocks.plugin.recordAppEvent.mockResolvedValue({ recorded: true })
    mocks.plugin.addListener.mockResolvedValueOnce(handle).mockResolvedValueOnce(null)

    expect(isAndroidNativeAgentAvailable()).toBe(true)
    await expect(getAndroidAgentStatus()).resolves.toBe(status)
    await expect(startAndroidAgent()).resolves.toBe(status)
    await expect(stopAndroidAgent()).resolves.toBe(status)
    await expect(cleanupAndroidAgent()).resolves.toBe(status)
    await expect(checkAndroidAppUpdate()).resolves.toBe(updateCheck)
    await expect(startAndroidAppUpdate()).resolves.toBe(true)
    await expect(startAndroidAppUpdate()).resolves.toBe(false)
    await expect(getRecentAndroidLogs()).resolves.toEqual(logs)
    expect(mocks.plugin.getRecentLogs).toHaveBeenLastCalledWith({ limit: 15 })
    await expect(getRecentAndroidLogs(5)).resolves.toEqual([])
    expect(mocks.plugin.getRecentLogs).toHaveBeenLastCalledWith({ limit: 5 })

    const callback = vi.fn()
    await expect(addAndroidAgentListener('deviceUnpaired', callback)).resolves.toBe(handle)
    expect(mocks.plugin.addListener).toHaveBeenCalledWith('deviceUnpaired', callback)
    await expect(addAndroidAgentListener('other', callback)).resolves.toBeNull()

    await recordAndroidAppEvent('info', 'setup', 'Provisioned')
    expect(mocks.plugin.recordAppEvent).toHaveBeenCalledWith({
      level: 'info',
      category: 'setup',
      message: 'Provisioned',
    })
  })

  it('swallows native event logging failures', async () => {
    mocks.native = true
    mocks.platform = 'android'
    mocks.plugin.recordAppEvent.mockRejectedValue(new Error('bridge unavailable'))

    await expect(recordAndroidAppEvent('error', 'test', 'fail')).resolves.toBeUndefined()
  })
})
