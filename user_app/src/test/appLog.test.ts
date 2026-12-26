import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

const mocks = vi.hoisted(() => ({
  app: {
    isPackaged: false,
    getPath: vi.fn(() => '/user-data'),
  },
  fs: {
    readFileSync: vi.fn(),
    mkdirSync: vi.fn(),
    writeFileSync: vi.fn(),
    chmodSync: vi.fn(),
  },
  appLogFilePath: vi.fn((...args: unknown[]) => {
    void args
    return '/logs/app-events.json'
  }),
}))

vi.mock('electron', () => ({
  app: mocks.app,
}))

vi.mock('node:fs', () => ({
  default: mocks.fs,
}))

vi.mock('../../electron/runtimePaths', () => ({
  appLogFilePath: (...args: unknown[]) => mocks.appLogFilePath(...args),
}))

import {
  MAX_APP_LOG_ENTRIES,
  getAppLogFile,
  readAppLog,
  recordAppEvent,
  safeError,
  safeLog,
} from '../../electron/appLog'

beforeEach(() => {
  mocks.app.isPackaged = false
  mocks.app.getPath.mockReturnValue('/user-data')
  mocks.fs.readFileSync.mockReset()
  mocks.fs.mkdirSync.mockReset()
  mocks.fs.writeFileSync.mockReset()
  mocks.fs.chmodSync.mockReset()
  mocks.appLogFilePath.mockReset()
  mocks.appLogFilePath.mockReturnValue('/logs/app-events.json')
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllEnvs()
})

describe('appLog', () => {
  it('writes guarded console messages and survives console failures', () => {
    const logSpy = vi.spyOn(console, 'log').mockImplementation(() => {})
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})

    safeLog('hello')
    safeError('problem')
    expect(logSpy).toHaveBeenCalledWith('hello')
    expect(errorSpy).toHaveBeenCalledWith('problem')

    logSpy.mockImplementation(() => {
      throw new Error('broken pipe')
    })
    errorSpy.mockImplementation(() => {
      throw new Error('broken pipe')
    })
    expect(() => safeLog('ignored')).not.toThrow()
    expect(() => safeError('ignored')).not.toThrow()
  })

  it('reads the latest entries and tolerates missing or invalid logs', () => {
    const entries = Array.from({ length: MAX_APP_LOG_ENTRIES + 2 }, (_, index) => ({
      id: String(index),
      timestamp: '2026-01-01T00:00:00.000Z',
      level: 'info',
      category: 'test',
      message: `entry-${index}`,
    }))
    mocks.fs.readFileSync.mockReturnValueOnce(JSON.stringify(entries))
    const latest = readAppLog()
    expect(latest).toHaveLength(MAX_APP_LOG_ENTRIES)
    expect(latest[0].id).toBe('2')

    mocks.fs.readFileSync.mockReturnValueOnce('null')
    expect(readAppLog()).toEqual([])

    mocks.fs.readFileSync.mockImplementationOnce(() => {
      throw new Error('missing file')
    })
    expect(readAppLog()).toEqual([])
  })

  it('records events, trims old entries, and reports write failures', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    const existing = Array.from({ length: MAX_APP_LOG_ENTRIES }, (_, index) => ({
      id: String(index),
      timestamp: '2026-01-01T00:00:00.000Z',
      level: 'info',
      category: 'test',
      message: `old-${index}`,
    }))
    mocks.fs.readFileSync.mockReturnValue(JSON.stringify(existing))

    recordAppEvent('warning', 'setup', 'New event')

    expect(mocks.fs.mkdirSync).toHaveBeenCalledWith('/logs', {
      recursive: true,
      mode: 0o700,
    })
    expect(mocks.fs.chmodSync).toHaveBeenCalledWith('/logs/app-events.json', 0o600)
    const written = JSON.parse(mocks.fs.writeFileSync.mock.calls[0][1] as string)
    expect(written).toHaveLength(MAX_APP_LOG_ENTRIES)
    expect(written[written.length - 1]).toMatchObject({
      level: 'warning',
      category: 'setup',
      message: 'New event',
    })
    expect(written[0].id).toBe('1')

    mocks.fs.writeFileSync.mockImplementationOnce(() => {
      throw new Error('disk full')
    })
    recordAppEvent('info', 'test', 'Fails')
    expect(errorSpy).toHaveBeenCalledWith(
      expect.stringContaining('[app-log] Failed to write event:'),
    )
  })

  it('passes runtime path inputs to the shared app log path resolver', () => {
    vi.stubEnv('PROGRAMDATA', 'C:\\ProgramData')
    const file = getAppLogFile()

    expect(file).toBe('/logs/app-events.json')
    expect(mocks.appLogFilePath).toHaveBeenCalledWith(
      expect.objectContaining({
        programData: 'C:\\ProgramData',
        userData: '/user-data',
        packaged: false,
      }),
    )
  })
})
