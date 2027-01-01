import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import path from 'node:path'

const mocks = vi.hoisted(() => {
  const handlers: Record<string, (...args: unknown[]) => unknown> = {}
  const nativeHandlers: Record<string, (...args: unknown[]) => unknown> = {}
  const powerHandlers: Record<string, () => void> = {}
  const nativeAutoUpdater = {
    on: vi.fn((event: string, handler: (...args: unknown[]) => unknown) => {
      nativeHandlers[event] = handler
    }),
  }
  const autoUpdater = {
    on: vi.fn((event: string, handler: (...args: unknown[]) => unknown) => {
      handlers[event] = handler
    }),
    checkForUpdates: vi.fn(),
    downloadUpdate: vi.fn(),
    quitAndInstall: vi.fn(),
    channel: 'latest',
    allowDowngrade: false,
    disableDifferentialDownload: false,
    autoDownload: false,
    __wired: false,
  }
  return {
    handlers,
    nativeHandlers,
    powerHandlers,
    nativeAutoUpdater,
    autoUpdater,
    app: {
      isPackaged: true,
      getVersion: vi.fn(),
      relaunch: vi.fn(),
      exit: vi.fn(),
    },
    browserWindows: [] as Array<{ webContents: { send: ReturnType<typeof vi.fn> } }>,
    notificationCtor: vi.fn(),
    notificationShow: vi.fn(),
    notificationThrows: false,
    powerMonitorOn: vi.fn((event: string, handler: () => void) => {
      powerHandlers[event] = handler
    }),
    fs: { existsSync: vi.fn() },
    execFileImpl: vi.fn(),
    recordAppEvent: vi.fn(),
    getProjectRoot: vi.fn(),
    readCredentialsFile: vi.fn(),
    resolveBackendUrl: vi.fn(),
    fetch: vi.fn(),
  }
})

vi.mock('electron', () => ({
  app: mocks.app,
  autoUpdater: mocks.nativeAutoUpdater,
  BrowserWindow: {
    getAllWindows: () => mocks.browserWindows,
  },
  Notification: class {
    constructor(options: Record<string, unknown>) {
      mocks.notificationCtor(options)
      if (mocks.notificationThrows) throw new Error('notifications unavailable')
    }
    show() {
      mocks.notificationShow()
    }
  },
  powerMonitor: {
    on: (...args: Parameters<typeof mocks.powerMonitorOn>) => mocks.powerMonitorOn(...args),
  },
}))

vi.mock('electron-updater', () => ({
  autoUpdater: mocks.autoUpdater,
}))

vi.mock('node:fs', () => ({ default: mocks.fs }))

vi.mock('node:child_process', async () => {
  const util = await import('node:util')
  const execFile = (...args: unknown[]) => mocks.execFileImpl(...args)
  Object.assign(execFile, {
    [util.promisify.custom]: (...args: unknown[]) =>
      new Promise((resolve, reject) => {
        const callback = (error: unknown, stdout = '', stderr = '') => {
          if (error) reject(error)
          else resolve({ stdout, stderr })
        }
        mocks.execFileImpl(...args, callback)
      }),
  })
  return {
    default: { execFile },
    execFile,
  }
})

vi.mock('../../electron/appLog', () => ({
  recordAppEvent: (...args: unknown[]) => mocks.recordAppEvent(...args),
}))

vi.mock('../../electron/appPaths', () => ({
  getProjectRoot: (...args: unknown[]) => mocks.getProjectRoot(...args),
}))

vi.mock('../../electron/credentials', () => ({
  readCredentialsFile: (...args: unknown[]) => mocks.readCredentialsFile(...args),
  resolveBackendUrl: (...args: unknown[]) => mocks.resolveBackendUrl(...args),
}))

interface UpdateModule {
  UPDATE_FOCUS_MIN_GAP_MS: number
  configureUpdater: (hooks: {
    refreshUpdateIndicators: () => void
    prepareAndQuitAndInstall: () => Promise<void>
    stopDeviceProcessesForUpdate: () => void
    resumeAfterFailedInstall: () => void | Promise<void>
  }) => void
  getAvailableUpdateVersion: () => string | null
  quitAndInstallUpdate: () => void
  getUpdateSnapshot: () => {
    state: { kind: string }
    currentVersion: string
    mode: string
    lastCheckedAt: string | null
  }
  performUpdateCheck: () => Promise<Record<string, unknown>>
  maybeRunAutoUpdateCheck: (minGapMs: number) => void
  scheduleAutoUpdateChecks: () => void
  runOneShotUpdate: (commandId?: string) => Promise<Record<string, unknown>>
  runRollback: (commandId?: string) => Promise<Record<string, unknown>>
}

type ExecResult = { stdout?: string }
type ExecHandler = (
  command: string,
  args: string[],
  options: unknown,
) => ExecResult | Promise<ExecResult>

function setExecFile(handler: ExecHandler): void {
  mocks.execFileImpl.mockImplementation((...raw: unknown[]) => {
    const callback = raw[raw.length - 1] as (
      error: unknown,
      stdout?: string,
      stderr?: string,
    ) => void
    const command = raw[0] as string
    const args = (raw[1] as string[] | undefined) ?? []
    Promise.resolve()
      .then(() => handler(command, args, raw[2]))
      .then(
        (result) => callback(null, result?.stdout ?? '', ''),
        (error) => callback(error),
      )
  })
}

interface GitOptions {
  branch?: string | null
  headSha?: string | null
  currentTag?: string | null
  tags?: string | null
  dirty?: string
  upstream?: string | null
  ahead?: string | null
  behind?: string | null
  fetchError?: unknown
  pullError?: unknown
}

interface GitValues {
  branch: string | null
  headSha: string | null
  currentTag: string | null
  tags: string | null
  dirty: string
  upstream: string | null
  ahead: string | null
  behind: string | null
  fetchError?: unknown
  pullError?: unknown
}

function gitOutputFor(args: string[], values: GitValues): ExecResult | undefined {
  const joined = args.join(' ')
  const direct: Record<string, string | null> = {
    'rev-parse --abbrev-ref HEAD': values.branch,
    'rev-parse --short HEAD': values.headSha,
    'describe --tags --exact-match HEAD': values.currentTag,
    'tag --list --sort=-version:refname': values.tags,
    'status --porcelain': values.dirty,
    'rev-parse --abbrev-ref --symbolic-full-name @{u}': values.upstream,
  }
  if (Object.prototype.hasOwnProperty.call(direct, joined)) {
    const value = direct[joined]
    if (value === null) throw new Error('git command failed')
    return { stdout: value }
  }
  if (args[0] === 'rev-list' && args[1] === '--count') {
    const value = args[2].endsWith('..HEAD')
      ? values.ahead
      : args[2].startsWith('HEAD..')
        ? values.behind
        : ''
    if (value === null) throw new Error('git command failed')
    return { stdout: value }
  }
  return undefined
}

function handleGitCommand(args: string[], values: GitValues): ExecResult | undefined {
  if (args[0] === 'fetch') {
    if (values.fetchError) throw values.fetchError
    return { stdout: '' }
  }
  if (args[0] === 'pull') {
    if (values.pullError) throw values.pullError
    return { stdout: '' }
  }
  return gitOutputFor(args, values)
}

function setupGit(options: GitOptions = {}): void {
  const values: GitValues = {
    branch: 'main',
    headSha: 'abc1234',
    currentTag: null,
    tags: null,
    dirty: '',
    upstream: 'origin/main',
    ahead: '0',
    behind: '0',
    ...options,
  }
  setExecFile((command, args) => {
    if (command !== 'git') return { stdout: '' }
    return handleGitCommand(args, values) ?? { stdout: '' }
  })
}

async function flushPromises(rounds = 50): Promise<void> {
  for (let index = 0; index < rounds; index += 1) await Promise.resolve()
}

const originalPlatform = process.platform

function setPlatform(platform: NodeJS.Platform): void {
  Object.defineProperty(process, 'platform', { value: platform, configurable: true })
}

let updater: UpdateModule
const updateStateHooks = {
  refreshUpdateIndicators: vi.fn(),
  prepareAndQuitAndInstall: vi.fn(async () => {}),
  stopDeviceProcessesForUpdate: vi.fn(),
  resumeAfterFailedInstall: vi.fn(async () => {}),
}

beforeEach(async () => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  for (const key of Object.keys(mocks.handlers)) delete mocks.handlers[key]
  for (const key of Object.keys(mocks.nativeHandlers)) delete mocks.nativeHandlers[key]
  for (const key of Object.keys(mocks.powerHandlers)) delete mocks.powerHandlers[key]
  mocks.nativeAutoUpdater.on.mockReset()
  mocks.autoUpdater.__wired = false
  mocks.autoUpdater.channel = 'latest'
  mocks.autoUpdater.allowDowngrade = false
  mocks.autoUpdater.disableDifferentialDownload = false
  mocks.autoUpdater.autoDownload = false
  mocks.autoUpdater.checkForUpdates.mockReset().mockResolvedValue(undefined)
  mocks.autoUpdater.downloadUpdate.mockReset().mockResolvedValue(undefined)
  mocks.autoUpdater.quitAndInstall.mockReset()
  mocks.app.isPackaged = true
  mocks.app.getVersion.mockReset().mockReturnValue('0.3.66')
  mocks.app.relaunch.mockReset()
  mocks.app.exit.mockReset()
  mocks.browserWindows = [{ webContents: { send: vi.fn() } }]
  mocks.notificationCtor.mockReset()
  mocks.notificationShow.mockReset()
  mocks.notificationThrows = false
  mocks.fs.existsSync.mockReset().mockReturnValue(false)
  mocks.recordAppEvent.mockReset()
  mocks.getProjectRoot.mockReset().mockReturnValue('/repo')
  mocks.readCredentialsFile.mockReset().mockReturnValue({})
  mocks.resolveBackendUrl.mockReset().mockImplementation((creds: Record<string, string>) => {
    return creds.backend_url || 'http://localhost:8000'
  })
  mocks.fetch.mockReset().mockResolvedValue({ ok: true, status: 200 })
  setExecFile(() => ({ stdout: '' }))
  setPlatform(originalPlatform)
  updateStateHooks.refreshUpdateIndicators.mockReset()
  updateStateHooks.prepareAndQuitAndInstall.mockReset().mockResolvedValue(undefined)
  updateStateHooks.stopDeviceProcessesForUpdate.mockReset()
  updateStateHooks.resumeAfterFailedInstall.mockReset().mockResolvedValue(undefined)
  vi.stubGlobal('fetch', (...args: unknown[]) => mocks.fetch(...args))
  vi.resetModules()
  updater = (await import('../../electron/updater')) as UpdateModule
  updater.configureUpdater(updateStateHooks)
})

afterEach(() => {
  vi.clearAllTimers()
  setPlatform(originalPlatform)
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('updater state and update checks', () => {
  it('reports snapshots, update mode, and quit action', () => {
    expect(updater.getUpdateSnapshot()).toEqual({
      state: { kind: 'idle' },
      currentVersion: '0.3.66',
      mode: 'packaged',
      lastCheckedAt: null,
    })
    expect(updater.getAvailableUpdateVersion()).toBeNull()
    updater.quitAndInstallUpdate()
    expect(mocks.autoUpdater.quitAndInstall).toHaveBeenCalledTimes(1)

    mocks.app.isPackaged = false
    mocks.getProjectRoot.mockReturnValue('/repo')
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) => candidate === path.join('/repo', '.git'),
    )
    expect(updater.getUpdateSnapshot().mode).toBe('source')
    mocks.fs.existsSync.mockReturnValue(false)
    expect(updater.getUpdateSnapshot().mode).toBe('none')
  })

  it('performs source update checks for available, up-to-date, and fetch-failure outcomes', async () => {
    mocks.app.isPackaged = false
    mocks.getProjectRoot.mockReturnValue('/repo')
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) => candidate === path.join('/repo', '.git'),
    )
    const send = mocks.browserWindows[0].webContents.send

    setupGit({ behind: '1', ahead: '2', dirty: ' M file', branch: 'main' })
    let result = await updater.performUpdateCheck()
    expect(result).toMatchObject({
      status: 'available',
      version: '+1 commit',
      detail:
        '1 commit behind origin/main · 2 local commit(s) ahead · working tree has uncommitted changes',
    })
    expect(updater.getAvailableUpdateVersion()).toBe('+1 commit')
    expect(send).toHaveBeenCalledWith(
      'app:update:status',
      expect.objectContaining({
        state: {
          kind: 'available',
          version: '+1 commit',
          detail: expect.any(String),
          channel: 'source',
        },
      }),
    )
    expect(updateStateHooks.refreshUpdateIndicators).toHaveBeenCalled()

    setupGit({ behind: '2', ahead: '0', dirty: '', branch: 'main' })
    result = await updater.performUpdateCheck()
    expect(result.version).toBe('+2 commits')

    setupGit({ behind: '1', tags: 'v2.0.0\nv1.0.0', branch: 'main' })
    result = await updater.performUpdateCheck()
    expect(result).toMatchObject({
      status: 'available',
      version: 'v2.0.0',
      detail: '1 commit behind origin/main',
    })

    setupGit({ behind: '0', dirty: ' M x', branch: 'main' })
    result = await updater.performUpdateCheck()
    expect(result).toMatchObject({
      status: 'not-available',
      detail: 'Up to date with origin/main · working tree has uncommitted changes',
    })
    expect(updater.getAvailableUpdateVersion()).toBeNull()

    setupGit({
      fetchError: new Error('line1\nline2'),
      branch: null,
      headSha: null,
      tags: null,
      upstream: null,
      ahead: null,
      behind: null,
    })
    result = await updater.performUpdateCheck()
    expect(result).toMatchObject({
      status: 'error',
      message: 'Could not reach the origin to check for updates (line1 line2)',
      info: { branch: '?', headSha: '?', fetchSucceeded: false },
    })
  })

  it('coalesces overlapping update checks', async () => {
    mocks.app.isPackaged = true
    let resolveCheck: ((value?: unknown) => void) | undefined
    mocks.autoUpdater.checkForUpdates.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveCheck = resolve
        }),
    )
    const first = updater.performUpdateCheck()
    const second = updater.performUpdateCheck()
    expect(second).toBe(first)
    updater.maybeRunAutoUpdateCheck(0)

    resolveCheck?.()
    await expect(first).resolves.toMatchObject({ status: 'checking' })
    expect(mocks.autoUpdater.checkForUpdates).toHaveBeenCalledTimes(1)
  })

  it('performs packaged checks, maps errors, and handles disabled builds', async () => {
    mocks.app.isPackaged = true
    let result = await updater.performUpdateCheck()
    expect(result).toEqual({
      mode: 'packaged',
      status: 'checking',
      currentVersion: '0.3.66',
    })
    expect(mocks.autoUpdater.checkForUpdates).toHaveBeenCalledTimes(1)
    expect(mocks.autoUpdater.on).toHaveBeenCalledWith('checking-for-update', expect.any(Function))
    await updater.performUpdateCheck()
    expect(
      mocks.autoUpdater.on.mock.calls.filter(([event]) => event === 'update-available'),
    ).toHaveLength(1)

    const cases: Array<[unknown, string]> = [
      [
        new Error('403 Forbidden'),
        'Update feed unavailable (access denied). The downloads may not be published yet.',
      ],
      [
        new Error('404 not found'),
        'No update feed found. The server may not have published this release yet.',
      ],
      ['network timeout', 'Could not reach the update server. Check your network connection.'],
      [new Error('x'.repeat(250)), `${'x'.repeat(197)}...`],
      [new Error('plain error'), 'plain error'],
    ]
    for (const [error, expected] of cases) {
      mocks.autoUpdater.checkForUpdates.mockRejectedValueOnce(error)
      result = await updater.performUpdateCheck()
      expect(result).toMatchObject({ status: 'error', message: expected })
    }

    mocks.app.isPackaged = false
    mocks.getProjectRoot.mockReturnValue(null)
    result = await updater.performUpdateCheck()
    expect(result).toMatchObject({
      status: 'disabled',
      message: 'This build was neither installed from a package nor run from a source checkout',
    })
  })
})

describe('updater event handlers and one-shot flows', () => {
  it('handles lifecycle events and notifications in packaged mode', async () => {
    mocks.app.isPackaged = true
    await updater.performUpdateCheck()
    const send = mocks.browserWindows[0].webContents.send
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)

    emit('checking-for-update')
    expect(send).toHaveBeenCalledWith(
      'app:update:status',
      expect.objectContaining({ state: { kind: 'checking', channel: 'packaged' } }),
    )
    emit('download-progress', { percent: 42.6 })
    expect(send).toHaveBeenCalledWith(
      'app:update:status',
      expect.objectContaining({ state: { kind: 'downloading', percent: 43 } }),
    )

    emit('update-available', { version: '1.2.3' })
    expect(updater.getAvailableUpdateVersion()).toBe('1.2.3')
    expect(mocks.notificationCtor).toHaveBeenCalledWith({
      title: 'HOMEPOT Agent update available',
      body: 'Version 1.2.3 is ready to download.',
    })
    expect(mocks.notificationShow).toHaveBeenCalledTimes(1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith('info', 'updater', 'Update available v1.2.3')

    mocks.notificationThrows = true
    emit('update-available', { version: '1.2.4' })
    expect(() => emit('update-available', { version: '1.2.5' })).not.toThrow()

    emit('update-downloaded', { version: '1.2.3' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith('info', 'updater', 'Update downloaded v1.2.3')
    expect(mocks.notificationCtor).toHaveBeenCalledWith({
      title: 'HOMEPOT Agent update ready',
      body: 'Version 1.2.3 has been downloaded. Restart to finish installing.',
    })
    expect(updateStateHooks.prepareAndQuitAndInstall).not.toHaveBeenCalled()

    emit('update-not-available')
    expect(updater.getAvailableUpdateVersion()).toBeNull()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith('info', 'updater', 'Update not available')
    expect(updater.getUpdateSnapshot().state).toEqual({ kind: 'not-available' })
  })

  it('runs a packaged one-shot update and reports result retries before restarting', async () => {
    mocks.app.isPackaged = true
    setPlatform('linux')
    mocks.readCredentialsFile.mockReturnValue({ device_id: 'dev-1', api_key: 'key-1' })
    mocks.resolveBackendUrl.mockReturnValue('https://backend.example')
    mocks.fetch
      .mockRejectedValueOnce(new Error('network interrupt'))
      .mockResolvedValueOnce({ ok: false, status: 500 })
      .mockResolvedValueOnce({ ok: true, status: 200 })

    await expect(updater.runOneShotUpdate('cmd-1')).resolves.toMatchObject({
      status: 'checking',
    })
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)
    emit('update-available', { version: '1.2.3' })
    expect(mocks.autoUpdater.downloadUpdate).toHaveBeenCalledTimes(1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith('info', 'updater', 'Update available v1.2.3')

    emit('update-downloaded', { version: '1.2.3' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'updater',
      'Restarting to install the update',
    )
    await flushPromises()
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()

    expect(mocks.fetch).toHaveBeenCalledTimes(3)
    expect(mocks.fetch).toHaveBeenLastCalledWith(
      'https://backend.example/api/v1/devices/cmd-1/status',
      {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          'X-Device-ID': 'dev-1',
          'X-API-Key': 'key-1',
        },
        body: JSON.stringify({
          status: 'completed',
          result: { message: 'update downloaded; restarting to install' },
        }),
      },
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'updater',
      'Command result report failed (attempt 1): Error: network interrupt',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'updater',
      'Command result report HTTP 500 (attempt 2)',
    )
    expect(updateStateHooks.prepareAndQuitAndInstall).toHaveBeenCalledTimes(1)
  })

  it('handles one-shot updates without a command id plus not-available and error events', async () => {
    mocks.app.isPackaged = true
    setPlatform('linux')
    await updater.runOneShotUpdate()
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)
    emit('update-downloaded', { version: '1.2.0' })
    await flushPromises()
    expect(updateStateHooks.prepareAndQuitAndInstall).toHaveBeenCalledTimes(1)
    expect(mocks.fetch).not.toHaveBeenCalled()

    mocks.readCredentialsFile.mockReturnValue({ device_id: 'dev-1', api_key: 'key-1' })
    await updater.runOneShotUpdate('cmd-2')
    emit('update-not-available')
    await flushPromises()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith('info', 'updater', 'Update not available')
    expect(JSON.parse(String(mocks.fetch.mock.calls.at(-1)?.[1]?.body))).toEqual({
      status: 'completed',
      result: { message: 'no update available' },
    })

    await updater.runOneShotUpdate('cmd-3')
    emit('download-progress', { percent: 50 })
    emit('error', new Error('403 forbidden'))
    await flushPromises()
    expect(updater.getUpdateSnapshot().state).toEqual({ kind: 'idle' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'updater',
      'Update error: 403 forbidden',
    )
    expect(JSON.parse(String(mocks.fetch.mock.calls.at(-1)?.[1]?.body))).toEqual({
      status: 'failed',
      result: {
        message: 'Update feed unavailable (access denied). The downloads may not be published yet.',
      },
    })

    emit('error', new Error('boom'))
    expect(updater.getUpdateSnapshot().state).toEqual({ kind: 'error', message: 'boom' })
  })

  it('waits for the native Squirrel update event before installing on macOS', async () => {
    mocks.app.isPackaged = true
    setPlatform('darwin')
    await updater.runOneShotUpdate('cmd-mac')
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)
    const emitNative = (event: string, ...args: unknown[]) =>
      mocks.nativeHandlers[event]?.(...args)

    emit('update-available', { version: '1.2.3' })
    expect(mocks.autoUpdater.downloadUpdate).toHaveBeenCalledTimes(1)
    emit('update-downloaded', { version: '1.2.3' })
    await flushPromises()
    expect(updateStateHooks.prepareAndQuitAndInstall).not.toHaveBeenCalled()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'updater',
      'Waiting for macOS updater to stage the update bundle',
    )

    emitNative('update-downloaded')
    await flushPromises()
    expect(updateStateHooks.prepareAndQuitAndInstall).toHaveBeenCalledTimes(1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'updater',
      'Restarting to install the update',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'updater',
      'macOS updater staged the update bundle',
    )
  })

  it('keeps a macOS install pending across a repeated update-available check', async () => {
    mocks.app.isPackaged = true
    setPlatform('darwin')
    await updater.runOneShotUpdate()
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)
    const emitNative = (event: string, ...args: unknown[]) =>
      mocks.nativeHandlers[event]?.(...args)

    emit('update-available', { version: '1.2.3' })
    emit('update-downloaded', { version: '1.2.3' })
    await flushPromises()
    expect(mocks.autoUpdater.downloadUpdate).toHaveBeenCalledTimes(1)

    emit('update-available', { version: '1.2.3' })
    await flushPromises()
    expect(mocks.autoUpdater.downloadUpdate).toHaveBeenCalledTimes(1)
    expect(updater.getUpdateSnapshot().state).toEqual({ kind: 'downloaded', version: '1.2.3' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'updater',
      'Ignoring repeated update-available v1.2.3 while macOS updater stages the update',
    )
    expect(updateStateHooks.prepareAndQuitAndInstall).not.toHaveBeenCalled()

    emitNative('update-downloaded')
    await flushPromises()
    expect(updateStateHooks.prepareAndQuitAndInstall).toHaveBeenCalledTimes(1)
  })

  it('ignores stale native readiness for a new macOS download attempt', async () => {
    mocks.app.isPackaged = true
    setPlatform('darwin')
    await updater.runOneShotUpdate()
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)
    const emitNative = (event: string, ...args: unknown[]) =>
      mocks.nativeHandlers[event]?.(...args)

    emit('update-available', { version: '1.2.3' })
    emit('update-downloaded', { version: '1.2.3' })
    emitNative('update-downloaded')
    await flushPromises()
    expect(updateStateHooks.prepareAndQuitAndInstall).toHaveBeenCalledTimes(1)
    updateStateHooks.prepareAndQuitAndInstall.mockClear()

    await updater.runOneShotUpdate()
    emit('update-available', { version: '1.2.4' })
    emit('update-downloaded', { version: '1.2.4' })
    await flushPromises()
    expect(updateStateHooks.prepareAndQuitAndInstall).not.toHaveBeenCalled()

    emitNative('update-downloaded')
    await flushPromises()
    expect(updateStateHooks.prepareAndQuitAndInstall).toHaveBeenCalledTimes(1)
  })

  it('clears a pending macOS install when the native updater errors', async () => {
    mocks.app.isPackaged = true
    setPlatform('darwin')
    await updater.runOneShotUpdate('cmd-mac-error')
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)
    emit('update-available', { version: '1.2.3' })
    emit('update-downloaded', { version: '1.2.3' })
    emit('error', new Error('Could not connect to the server.'))
    await flushPromises()
    expect(updater.getUpdateSnapshot().state).toEqual({
      kind: 'error',
      message: 'Could not connect to the server.',
    })
    expect(updateStateHooks.prepareAndQuitAndInstall).not.toHaveBeenCalled()

    mocks.nativeHandlers['update-downloaded']?.()
    await flushPromises()
    expect(updateStateHooks.prepareAndQuitAndInstall).not.toHaveBeenCalled()
  })

  it('maps macOS signature validation failures to an actionable manual-update message', async () => {
    mocks.app.isPackaged = true
    await updater.performUpdateCheck()
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)

    updater.quitAndInstallUpdate()
    emit(
      'error',
      new Error(
        'Code signature at URL file:///tmp/update/HOMEPOT%20Agent.app/ did not pass validation: code failed to satisfy specified code requirement(s)',
      ),
    )
    await flushPromises()

    expect(updater.getUpdateSnapshot().state).toEqual({
      kind: 'error',
      message:
        'Automatic update could not be installed because this macOS build is not Developer ID signed. Install the latest DMG or ZIP manually from the Downloads page.',
    })
    expect(updateStateHooks.resumeAfterFailedInstall).toHaveBeenCalledTimes(1)

    // A later check/download error must not trigger install-failure recovery.
    emit('error', new Error('network timeout'))
    expect(updateStateHooks.resumeAfterFailedInstall).toHaveBeenCalledTimes(1)
  })

  it('resumes device processes when quitAndInstall throws synchronously', async () => {
    mocks.app.isPackaged = true
    await updater.performUpdateCheck()
    mocks.autoUpdater.quitAndInstall.mockImplementationOnce(() => {
      throw new Error('installer rejected')
    })

    updater.quitAndInstallUpdate()
    await flushPromises()

    expect(updater.getUpdateSnapshot().state).toEqual({
      kind: 'error',
      message: 'installer rejected',
    })
    expect(updateStateHooks.resumeAfterFailedInstall).toHaveBeenCalledTimes(1)
  })

  it('handles rollback outcomes and optional restore-to-latest behavior', async () => {
    mocks.app.isPackaged = true
    setPlatform('linux')
    await updater.runRollback()
    expect(mocks.autoUpdater.channel).toBe('previous')
    expect(mocks.autoUpdater.allowDowngrade).toBe(true)
    expect(mocks.autoUpdater.disableDifferentialDownload).toBe(true)
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)
    emit('update-available', { version: '1.1.0' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'updater',
      'Previous version v1.1.0 available',
    )
    expect(mocks.autoUpdater.downloadUpdate).toHaveBeenCalledTimes(1)
    emit('update-downloaded', { version: '1.1.0' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'updater',
      'Restarting to install the previous version',
    )
    await flushPromises()
    expect(updateStateHooks.prepareAndQuitAndInstall).toHaveBeenCalledTimes(1)
  })

  it('restores latest channel on unavailable rollback and rolls back command failures', async () => {
    mocks.app.isPackaged = true
    mocks.readCredentialsFile.mockReturnValue({ device_id: 'dev-1', api_key: 'key-1' })
    await updater.runRollback('cmd-rb')
    const emit = (event: string, ...args: unknown[]) => mocks.handlers[event]?.(...args)
    emit('update-not-available')
    await flushPromises()
    expect(mocks.autoUpdater.channel).toBe('latest')
    expect(mocks.autoUpdater.allowDowngrade).toBe(false)
    expect(mocks.autoUpdater.disableDifferentialDownload).toBe(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'updater',
      'No previous version available to roll back to',
    )
    expect(JSON.parse(String(mocks.fetch.mock.calls.at(-1)?.[1]?.body))).toEqual({
      status: 'completed',
      result: { message: 'no previous version available to roll back to' },
    })

    mocks.autoUpdater.checkForUpdates.mockRejectedValueOnce(new Error('403 forbidden'))
    const result = await updater.runRollback('cmd-rb2')
    await flushPromises()
    expect(result).toMatchObject({ status: 'error' })
    expect(mocks.autoUpdater.channel).toBe('latest')
    expect(JSON.parse(String(mocks.fetch.mock.calls.at(-1)?.[1]?.body))).toEqual({
      status: 'failed',
      result: {
        message: 'Update feed unavailable (access denied). The downloads may not be published yet.',
      },
    })

    mocks.app.getVersion.mockImplementationOnce(() => {
      throw new Error('version failed')
    })
    const thrown = await updater.runRollback('cmd-rb3')
    expect(thrown).toEqual({ status: 'error', message: 'version failed' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'updater',
      'Rollback failed: version failed',
    )
  })

  it('disables rollback and one-shot update on source builds', async () => {
    mocks.app.isPackaged = false
    mocks.getProjectRoot.mockReturnValue('/repo')
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) => candidate === path.join('/repo', '.git'),
    )
    mocks.readCredentialsFile.mockReturnValue({ device_id: 'dev-1', api_key: 'key-1' })
    await flushPromises()

    expect(await updater.runRollback('cmd-src')).toEqual({
      status: 'disabled',
      message: 'Rollback is only available for packaged builds',
    })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'updater',
      'Rollback is only available for packaged builds',
    )
    await flushPromises()
    expect(JSON.parse(String(mocks.fetch.mock.calls.at(-1)?.[1]?.body))).toEqual({
      status: 'failed',
      result: { message: 'Rollback is only available for packaged builds' },
    })

    mocks.getProjectRoot.mockReturnValue(null)
    expect(await updater.runRollback('cmd-none')).toEqual({ status: 'disabled' })
    expect(await updater.runOneShotUpdate('cmd-disabled')).toEqual({ status: 'disabled' })
    await flushPromises()
    expect(JSON.parse(String(mocks.fetch.mock.calls.at(-1)?.[1]?.body))).toEqual({
      status: 'failed',
      result: { message: 'updates not available for this build' },
    })
  })

  it('applies source updates successfully and reports failures', async () => {
    setPlatform('win32')
    mocks.app.isPackaged = false
    mocks.getProjectRoot.mockReturnValue('/repo')
    mocks.fs.existsSync.mockImplementation((candidate: string) => {
      return (
        candidate === path.join('/repo', '.git') ||
        candidate === path.join('/repo', 'user_app', 'package-lock.json')
      )
    })
    setupGit({ behind: '0', tags: 'v2.0.0\nv1.0.0', branch: 'main' })
    mocks.readCredentialsFile.mockReturnValue({ device_id: 'dev-1', api_key: 'key-1' })

    const result = await updater.runOneShotUpdate('cmd-src')

    expect(result).toEqual({
      status: 'downloaded',
      version: 'v2.0.0',
      detail: 'Source updated — restart to apply',
    })
    expect(updateStateHooks.stopDeviceProcessesForUpdate).toHaveBeenCalledTimes(2)
    expect(mocks.app.relaunch).toHaveBeenCalledTimes(1)
    expect(mocks.app.exit).toHaveBeenCalledWith(0)
    expect(
      mocks.execFileImpl.mock.calls.some(
        ([command, args]) => command === 'npm' && Array.isArray(args) && args.includes('install'),
      ),
    ).toBe(true)
    expect(
      mocks.execFileImpl.mock.calls.some(
        ([command, args]) =>
          String(command).endsWith('vite.cmd') && Array.isArray(args) && args.includes('build'),
      ),
    ).toBe(true)
    await flushPromises()
    expect(JSON.parse(String(mocks.fetch.mock.calls.at(-1)?.[1]?.body))).toEqual({
      status: 'completed',
      result: { message: 'update downloaded; restarting to install' },
    })

    setupGit({ behind: '0', pullError: 'pull failed\nline two' })
    const failed = await updater.runOneShotUpdate('cmd-src-fail')
    expect(failed).toEqual({
      status: 'error',
      message: 'Source update failed: pull failed line two',
    })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'updater',
      'Source update failed: pull failed line two',
    )
    await flushPromises()
    expect(JSON.parse(String(mocks.fetch.mock.calls.at(-1)?.[1]?.body))).toEqual({
      status: 'failed',
      result: { message: 'Source update failed: pull failed line two' },
    })
  })

  it('schedules auto checks and respects the focus throttle', async () => {
    mocks.app.isPackaged = true
    mocks.autoUpdater.checkForUpdates.mockResolvedValue(undefined)
    updater.scheduleAutoUpdateChecks()

    expect(mocks.powerHandlers['resume']).toBeTypeOf('function')
    expect(mocks.powerHandlers['unlock-screen']).toBeTypeOf('function')

    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(mocks.autoUpdater.checkForUpdates).toHaveBeenCalledTimes(1)

    mocks.powerHandlers['unlock-screen']()
    await flushPromises()
    expect(mocks.autoUpdater.checkForUpdates).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(120001)
    mocks.powerHandlers['unlock-screen']()
    await flushPromises()
    expect(mocks.autoUpdater.checkForUpdates).toHaveBeenCalledTimes(2)

    mocks.powerHandlers['resume']()
    await flushPromises()
    expect(mocks.autoUpdater.checkForUpdates).toHaveBeenCalledTimes(3)

    await vi.advanceTimersByTimeAsync(10 * 60 * 1000)
    await flushPromises()
    expect(mocks.autoUpdater.checkForUpdates).toHaveBeenCalledTimes(4)
  })
})
