import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import path from 'node:path'

const mocks = vi.hoisted(() => ({
  app: {
    isPackaged: true,
    getPath: vi.fn(() => '/user-data'),
  },
  fs: {
    existsSync: vi.fn(),
    mkdirSync: vi.fn(),
    writeFileSync: vi.fn(),
    readdirSync: vi.fn(),
    unlinkSync: vi.fn(),
    statSync: vi.fn(),
    renameSync: vi.fn(),
    appendFileSync: vi.fn(),
  },
  getProjectRoot: vi.fn((...args: unknown[]) => {
    void args
    return '/repo'
  }),
  deviceLogsDir: vi.fn((...args: unknown[]) => {
    void args
    return '/logs'
  }),
}))

vi.mock('electron', () => ({
  app: mocks.app,
}))

vi.mock('node:fs', () => ({
  default: mocks.fs,
}))

vi.mock('../../electron/appPaths', () => ({
  getProjectRoot: (...args: unknown[]) => mocks.getProjectRoot(...args),
}))

vi.mock('../../electron/runtimePaths', () => ({
  deviceLogsDir: (...args: unknown[]) => mocks.deviceLogsDir(...args),
}))

import { appendDeviceLog, deviceLogFile, removeDeviceLogs } from '../../electron/deviceLogs'

beforeEach(() => {
  mocks.app.isPackaged = true
  mocks.app.getPath.mockReturnValue('/user-data')
  for (const fn of Object.values(mocks.fs)) fn.mockReset()
  mocks.fs.existsSync.mockReturnValue(false)
  mocks.fs.existsSync.mockReturnValue(false)
  mocks.fs.readdirSync.mockReturnValue([])
  mocks.fs.statSync.mockReturnValue({ size: 10 })
  mocks.getProjectRoot.mockReset()
  mocks.getProjectRoot.mockReturnValue('/repo')
  mocks.deviceLogsDir.mockReset()
  mocks.deviceLogsDir.mockReturnValue('/logs')
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('deviceLogs', () => {
  it('creates a sanitized device log file and tolerates existing or failing paths', () => {
    const file = deviceLogFile('site/device', 'agent')

    expect(file).toBe(path.join('/logs', 'agent-site_device.log'))
    expect(mocks.fs.mkdirSync).toHaveBeenCalledWith('/logs', { recursive: true })
    expect(mocks.fs.writeFileSync).toHaveBeenCalledWith(
      file,
      expect.stringContaining("agent log for 'site_device' created"),
    )

    mocks.fs.writeFileSync.mockClear()
    mocks.fs.existsSync.mockReturnValue(true)
    expect(deviceLogFile('device', 'emulator')).toBe(path.join('/logs', 'emulator-device.log'))
    expect(mocks.fs.writeFileSync).not.toHaveBeenCalled()

    mocks.fs.mkdirSync.mockImplementationOnce(() => {
      throw new Error('read-only')
    })
    expect(deviceLogFile('device', 'agent')).toBeNull()
  })

  it('resolves the logs directory for packaged and dev runs', () => {
    mocks.app.isPackaged = false
    deviceLogFile('device', 'agent')
    expect(mocks.getProjectRoot).toHaveBeenCalledTimes(1)

    mocks.getProjectRoot.mockImplementation(() => {
      throw new Error('no root')
    })
    deviceLogFile('device', 'agent')
    expect(mocks.deviceLogsDir).toHaveBeenLastCalledWith(
      expect.objectContaining({ projectRoot: undefined, packaged: false }),
    )

    mocks.app.isPackaged = true
    deviceLogFile('device', 'agent')
    expect(mocks.deviceLogsDir).toHaveBeenLastCalledWith(
      expect.objectContaining({ packaged: true }),
    )
  })

  it('removes matching active and rotated logs, skipping unrelated or failing files', () => {
    mocks.fs.existsSync.mockReturnValue(false)
    expect(removeDeviceLogs('agent')).toBe(0)

    mocks.fs.existsSync.mockReturnValue(true)
    mocks.fs.readdirSync.mockImplementationOnce(() => {
      throw new Error('unreadable')
    })
    expect(removeDeviceLogs('agent')).toBe(0)

    mocks.fs.readdirSync.mockReturnValue([
      'agent-one.log',
      'agent-two.log.1',
      'agent-three.log.bak',
      'emulator-four.log',
      'agent-five.log.2',
    ])
    mocks.fs.unlinkSync.mockImplementation((entry: string) => {
      if (entry.endsWith('agent-five.log.2')) throw new Error('busy')
    })
    expect(removeDeviceLogs('agent')).toBe(2)
    expect(mocks.fs.unlinkSync).toHaveBeenCalledWith(path.join('/logs', 'agent-one.log'))
    expect(mocks.fs.unlinkSync).toHaveBeenCalledWith(path.join('/logs', 'agent-two.log.1'))
  })

  it('appends log lines and rotates large files with backup shifting', () => {
    appendDeviceLog(null, 'agent', 'ignored')
    expect(mocks.fs.appendFileSync).not.toHaveBeenCalled()

    appendDeviceLog('/logs/agent-device.log', 'agent', 'line')
    expect(mocks.fs.appendFileSync).toHaveBeenCalledWith(
      '/logs/agent-device.log',
      expect.stringContaining('[agent] line'),
    )

    mocks.fs.statSync.mockReturnValue({ size: 11 * 1024 * 1024 })
    mocks.fs.existsSync.mockReturnValue(true)
    appendDeviceLog('/logs/agent-device.log', 'agent', 'rotated')
    expect(mocks.fs.renameSync).toHaveBeenCalledWith(
      '/logs/agent-device.log.1',
      '/logs/agent-device.log.2',
    )
    expect(mocks.fs.renameSync).toHaveBeenCalledWith(
      '/logs/agent-device.log',
      '/logs/agent-device.log.1',
    )

    mocks.fs.appendFileSync.mockImplementationOnce(() => {
      throw new Error('append failed')
    })
    expect(() => appendDeviceLog('/logs/agent-device.log', 'agent', 'error')).not.toThrow()
  })
})
