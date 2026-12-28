import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

const mocks = vi.hoisted(() => ({
  app: { isPackaged: true },
  notificationCtor: vi.fn(),
  notificationShow: vi.fn(),
  fs: {
    readFileSync: vi.fn(),
    existsSync: vi.fn(),
    mkdirSync: vi.fn(),
    writeFileSync: vi.fn(),
    chmodSync: vi.fn(),
    rmSync: vi.fn(),
  },
  execFileSync: vi.fn(),
  spawn: vi.fn(),
  randomBytes: vi.fn(),
  recordAppEvent: vi.fn(),
  packagedBinary: vi.fn(),
  paths: {
    AGENT_DIR: '/machine/homepot/agent',
    AGENT_IPC_TOKEN_FILE: '/machine/homepot/agent/ipc-token',
    CREDENTIALS_DIR: '/home/tester/.homepot',
  },
  readCredentialsFile: vi.fn(),
  managedElevationStatus: vi.fn(),
  runWindowsElevationOp: vi.fn(),
  runPosixElevationOp: vi.fn(),
  installedCtlPath: vi.fn(),
  runOneShotUpdate: vi.fn(),
  runRollback: vi.fn(),
  fetch: vi.fn(),
}))

vi.mock('electron', () => ({
  app: mocks.app,
  Notification: class {
    constructor(options: Record<string, unknown>) {
      mocks.notificationCtor(options)
    }
    show() {
      mocks.notificationShow()
    }
  },
}))

vi.mock('node:fs', () => ({ default: mocks.fs }))

vi.mock('node:child_process', () => ({
  default: {
    execFileSync: (...args: unknown[]) => mocks.execFileSync(...args),
    spawn: (...args: unknown[]) => mocks.spawn(...args),
  },
  execFileSync: (...args: unknown[]) => mocks.execFileSync(...args),
  spawn: (...args: unknown[]) => mocks.spawn(...args),
}))

vi.mock('node:crypto', () => ({
  default: { randomBytes: (...args: unknown[]) => mocks.randomBytes(...args) },
  randomBytes: (...args: unknown[]) => mocks.randomBytes(...args),
}))

vi.mock('../../electron/appLog', () => ({
  recordAppEvent: (...args: unknown[]) => mocks.recordAppEvent(...args),
}))

vi.mock('../../electron/appPaths', () => ({
  packagedBinary: (...args: unknown[]) => mocks.packagedBinary(...args),
}))

vi.mock('../../electron/credentials', () => ({
  get AGENT_CONFIG_FILE() {
    return `${mocks.paths.AGENT_DIR}/agent-config.json`
  },
  get AGENT_DIR() {
    return mocks.paths.AGENT_DIR
  },
  get AGENT_IPC_TOKEN_FILE() {
    return mocks.paths.AGENT_IPC_TOKEN_FILE
  },
  get CREDENTIALS_DIR() {
    return mocks.paths.CREDENTIALS_DIR
  },
  readCredentialsFile: (...args: unknown[]) => mocks.readCredentialsFile(...args),
}))

vi.mock('../../electron/managedElevation', () => ({
  managedElevationStatus: (...args: unknown[]) => mocks.managedElevationStatus(...args),
  runWindowsElevationOp: (...args: unknown[]) => mocks.runWindowsElevationOp(...args),
  runPosixElevationOp: (...args: unknown[]) => mocks.runPosixElevationOp(...args),
  installedCtlPath: () => mocks.installedCtlPath(),
}))

vi.mock('../../electron/updater', () => ({
  runOneShotUpdate: (...args: unknown[]) => mocks.runOneShotUpdate(...args),
  runRollback: (...args: unknown[]) => mocks.runRollback(...args),
}))

interface ServiceModule {
  AGENT_IPC_HOST: string
  AGENT_IPC_PORT: number
  configureAgentService: (hooks: {
    writeAgentConfig: (options?: { serviceMode?: boolean }) => string | null
    notifyDeviceUnpaired: () => void
    resumeChildAgent?: () => void
  }) => void
  agentServiceRunning: (force?: boolean) => boolean
  agentServiceInstalled: () => boolean
  readOrCreateAgentIpcToken: () => string
  startServiceCommandExecutor: () => void
  wakeServiceAgent: () => boolean
  ensureAgentService: () => Promise<{ installed: boolean; reason: string | null }>
  removeAgentService: () => Promise<boolean>
  stopAgentServiceForUpdate: () => Promise<void>
  markServiceUpdateInProgress: () => void
}

const originalPlatform = process.platform

function setPlatform(platform: NodeJS.Platform): void {
  Object.defineProperty(process, 'platform', { value: platform, configurable: true })
}

async function flushPromises(rounds = 100): Promise<void> {
  for (let index = 0; index < rounds; index += 1) await Promise.resolve()
}

function createFakeChild() {
  const child = new EventEmitter() as EventEmitter & {
    pid: number
    stdout: PassThrough
    stderr: PassThrough
    unref: () => void
    kill: ReturnType<typeof vi.fn>
  }
  child.pid = 6001
  child.stdout = new PassThrough()
  child.stderr = new PassThrough()
  child.unref = vi.fn()
  child.kill = vi.fn()
  return child
}

function resultBodies(): Array<{ url: string; body: Record<string, unknown> }> {
  return mocks.fetch.mock.calls
    .filter(([url]) => String(url).includes('/result'))
    .map(([url, init]) => ({
      url: String(url),
      body: JSON.parse(String((init as RequestInit).body)),
    }))
}

let service: ServiceModule

beforeEach(async () => {
  vi.useFakeTimers()
  vi.resetAllMocks()
  vi.stubGlobal('fetch', (...args: unknown[]) => mocks.fetch(...args))
  mocks.app.isPackaged = true
  mocks.fs.readFileSync.mockReturnValue('token-1\n')
  mocks.fs.existsSync.mockReturnValue(false)
  mocks.execFileSync.mockReturnValue('STATE : 4 RUNNING')
  mocks.spawn.mockReturnValue({ pid: 4242, unref: vi.fn() })
  mocks.randomBytes.mockReturnValue({ toString: () => 'minted-token' })
  mocks.packagedBinary.mockReturnValue(null)
  mocks.managedElevationStatus.mockReturnValue({ provisioned: true })
  mocks.runWindowsElevationOp.mockResolvedValue({ ok: true, stdout: '', stderr: '' })
  mocks.runPosixElevationOp.mockResolvedValue({ ok: true, stdout: '', stderr: '' })
  mocks.installedCtlPath.mockReturnValue('/usr/local/homepot/homepot-ctl')
  mocks.fetch.mockImplementation((url: string) => {
    if (String(url).endsWith('/ipc/commands/pending')) {
      return Promise.resolve({ ok: true, status: 200, json: async () => [] })
    }
    return Promise.resolve({ ok: true, status: 200 })
  })
  mocks.runOneShotUpdate.mockResolvedValue({})
  mocks.runRollback.mockResolvedValue({})
  setPlatform(originalPlatform)
  vi.resetModules()
  service = (await import('../../electron/agentService')) as ServiceModule
})

afterEach(() => {
  vi.clearAllTimers()
  setPlatform(originalPlatform)
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('agentService windows service and token helpers', () => {
  it('queries and caches Windows service state and installation state', () => {
    setPlatform('aix')
    expect(service.agentServiceRunning()).toBe(false)
    expect(service.agentServiceInstalled()).toBe(false)

    setPlatform('win32')
    mocks.execFileSync.mockReturnValueOnce('STATE : 4 RUNNING')
    expect(service.agentServiceRunning()).toBe(true)
    expect(service.agentServiceRunning()).toBe(true)
    expect(mocks.execFileSync).toHaveBeenCalledTimes(1)

    mocks.execFileSync.mockReturnValueOnce('STATE : 1 STOPPED')
    expect(service.agentServiceRunning(true)).toBe(false)
    expect(mocks.execFileSync).toHaveBeenCalledTimes(2)

    mocks.execFileSync.mockReturnValueOnce('STATE : 2 START_PENDING')
    expect(service.agentServiceRunning(true)).toBe(true)
    expect(service.agentServiceInstalled()).toBe(true)

    mocks.execFileSync.mockImplementationOnce(() => {
      throw new Error('missing service')
    })
    expect(service.agentServiceInstalled()).toBe(false)
  })

  it('reads an existing IPC token or mints and persists a new one', () => {
    expect(service.readOrCreateAgentIpcToken()).toBe('token-1')

    mocks.fs.readFileSync.mockImplementationOnce(() => {
      throw new Error('missing token')
    })
    mocks.fs.existsSync.mockReturnValue(false)
    expect(service.readOrCreateAgentIpcToken()).toBe('minted-token')
    expect(mocks.fs.mkdirSync).toHaveBeenCalledWith(mocks.paths.AGENT_DIR, {
      recursive: true,
      mode: 0o700,
    })
    expect(mocks.fs.writeFileSync).toHaveBeenCalledWith(
      mocks.paths.AGENT_IPC_TOKEN_FILE,
      'minted-token',
      { mode: 0o600 },
    )
    expect(mocks.fs.chmodSync).toHaveBeenCalledWith(mocks.paths.AGENT_IPC_TOKEN_FILE, 0o600)

    mocks.fs.readFileSync.mockImplementationOnce(() => {
      throw new Error('missing token')
    })
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.fs.writeFileSync.mockImplementationOnce(() => {
      throw new Error('disk full')
    })
    expect(service.readOrCreateAgentIpcToken()).toBe('minted-token')
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Could not persist the agent IPC token: Error: disk full',
    )
  })
})

describe('agentService command executor', () => {
  it('drains pending app commands and posts their results', async () => {
    setPlatform('win32')
    const commands = [
      { command_id: 'lock-1', command_type: 'lock_screen', payload: {} },
      {
        command_id: 'start-1',
        command_type: 'start_program',
        payload: { path: '/usr/bin/app', args: ['--x'], working_dir: '/tmp' },
      },
      { command_id: 'stop-pid', command_type: 'stop_program', payload: { data: { pid: '42' } } },
      {
        command_id: 'stop-name',
        command_type: 'stop_program',
        payload: { data: { program: 'app.exe' } },
      },
      { command_id: 'notify-1', command_type: 'notify_user', payload: { message: 'Hello' } },
      { command_id: 'update-1', command_type: 'update_app', payload: {} },
      { command_id: 'rollback-1', command_type: 'rollback_app', payload: {} },
      { command_id: 'fail-1', command_type: 'notify_user', payload: {} },
      { command_id: 'ignore-1', command_type: 'run_command', payload: {} },
      { command_id: '', command_type: 'update_app', payload: {} },
      { command_id: 'ignore-1', command_type: 'run_command', payload: {} },
    ]
    mocks.fetch.mockImplementation((url: string, init?: RequestInit) => {
      if (String(url).endsWith('/ipc/commands/pending')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => commands })
      }
      if (String(init?.body ?? '').includes('"lock-1"')) {
        return Promise.resolve({ ok: true, status: 200 })
      }
      return Promise.resolve({ ok: true, status: 200 })
    })
    mocks.execFileSync.mockImplementation((command: string, args: string[]) => {
      if (command === 'taskkill' && args.includes('/IM')) throw new Error('no process')
      return ''
    })

    service.startServiceCommandExecutor()
    service.startServiceCommandExecutor()
    await flushPromises()

    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Agent service detected; polling the agent IPC queue for app commands',
    )
    expect(mocks.execFileSync).toHaveBeenCalledWith(
      'rundll32.exe',
      ['user32.dll,LockWorkStation'],
      expect.objectContaining({ stdio: 'ignore' }),
    )
    expect(mocks.spawn).toHaveBeenCalledWith(
      '/usr/bin/app',
      ['--x'],
      expect.objectContaining({ cwd: '/tmp', detached: true, stdio: 'ignore' }),
    )
    expect(mocks.notificationCtor).toHaveBeenCalledWith({
      title: 'Notification from HOMEPOT',
      body: 'Hello',
      timeoutType: 'never',
    })
    expect(mocks.notificationShow).toHaveBeenCalled()
    expect(mocks.runOneShotUpdate).toHaveBeenCalledWith('update-1')
    expect(mocks.runRollback).toHaveBeenCalledWith('rollback-1')
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Ignoring command ignore-1: not an app command: run_command',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'agent',
      "Command fail-1 rejected: A 'message' value is required",
    )

    const resultCalls = mocks.fetch.mock.calls.filter(([url]) => String(url).includes('/result'))
    const decoded = resultCalls.map(([url, init]) => ({
      url: String(url),
      body: JSON.parse(String((init as RequestInit).body)),
    }))
    expect(decoded).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          url: expect.stringContaining('/ipc/commands/lock-1/result'),
          body: { status: 'completed', result: { message: 'screen locked' } },
        }),
        expect.objectContaining({
          body: {
            status: 'completed',
            result: { message: 'program started', pid: 4242 },
          },
        }),
        expect.objectContaining({
          body: {
            status: 'completed',
            result: { message: 'program stopped', pid: 42, killed: 1 },
          },
        }),
        expect.objectContaining({
          body: {
            status: 'completed',
            result: { message: 'process not running', killed: 0 },
          },
        }),
        expect.objectContaining({
          body: { status: 'completed', result: { message: 'notification sent' } },
        }),
        expect.objectContaining({
          body: { status: 'completed', result: { message: 'update initiated' } },
        }),
        expect.objectContaining({
          body: { status: 'completed', result: { message: 'rollback initiated' } },
        }),
      ]),
    )
    // The stop_program by name reports the failed taskkill as not running.
    expect(decoded.some((entry) => entry.body.result?.killed === 0)).toBe(true)
    expect(decoded.some((entry) => entry.body.status === 'failed')).toBe(true)
    expect(mocks.fetch.mock.calls.some(([url]) => String(url).includes('ignore-1'))).toBe(false)

    const pendingCallsBefore = mocks.fetch.mock.calls.filter(([url]) =>
      String(url).endsWith('/ipc/commands/pending'),
    ).length
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    const pendingCallsAfter = mocks.fetch.mock.calls.filter(([url]) =>
      String(url).endsWith('/ipc/commands/pending'),
    ).length
    expect(pendingCallsAfter).toBe(pendingCallsBefore + 1)
  })

  it('runs run_command_unprivileged in the app user context and reports output', async () => {
    setPlatform('linux')
    const child = createFakeChild()
    mocks.spawn.mockReturnValue(child)
    const commands = [
      {
        command_id: 'unpriv-1',
        command_type: 'run_command_unprivileged',
        payload: { data: { command: 'id; whoami', timeout_seconds: 5 } },
      },
    ]
    mocks.fetch.mockImplementation((url: string) => {
      if (String(url).endsWith('/ipc/commands/pending')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => commands })
      }
      return Promise.resolve({ ok: true, status: 200 })
    })

    service.startServiceCommandExecutor()
    await flushPromises()

    expect(mocks.spawn).toHaveBeenCalledWith(
      '/bin/sh',
      ['-c', 'id; whoami'],
      expect.objectContaining({ stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true }),
    )
    child.stdout.write('uid=1000(user) gid=1000(user)\n')
    child.stderr.write('warn\n')
    child.emit('close', 0)
    await flushPromises()

    expect(resultBodies()).toEqual([
      {
        url: expect.stringContaining('/ipc/commands/unpriv-1/result'),
        body: {
          status: 'completed',
          result: {
            exit_code: 0,
            stdout: 'uid=1000(user) gid=1000(user)\n',
            stderr: 'warn\n',
            truncated: false,
          },
        },
      },
    ])
  })

  it('reports failed exit codes and truncated unprivileged shell output', async () => {
    setPlatform('darwin')
    const child = createFakeChild()
    mocks.spawn.mockReturnValue(child)
    const commands = [
      {
        command_id: 'unpriv-fail',
        command_type: 'run_command_unprivileged',
        payload: { command: 'false', timeout_seconds: 1 },
      },
    ]
    mocks.fetch.mockImplementation((url: string) => {
      if (String(url).endsWith('/ipc/commands/pending')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => commands })
      }
      return Promise.resolve({ ok: true, status: 200 })
    })

    service.startServiceCommandExecutor()
    await flushPromises()
    child.stdout.write(Buffer.alloc(70 * 1024, 'a'))
    child.emit('close', 2)
    await flushPromises()

    const [entry] = resultBodies()
    expect(entry.url).toContain('/ipc/commands/unpriv-fail/result')
    expect(entry.body).toEqual({
      status: 'failed',
      result: {
        exit_code: 2,
        stdout: 'a'.repeat(64 * 1024),
        stderr: '',
        truncated: true,
      },
    })
  })

  it('times out a run_command_unprivileged child and reports failure', async () => {
    setPlatform('linux')
    const child = createFakeChild()
    mocks.spawn.mockReturnValue(child)
    const commands = [
      {
        command_id: 'unpriv-timeout',
        command_type: 'run_command_unprivileged',
        payload: { command: 'sleep 30', timeout_seconds: 2 },
      },
    ]
    mocks.fetch.mockImplementation((url: string) => {
      if (String(url).endsWith('/ipc/commands/pending')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => commands })
      }
      return Promise.resolve({ ok: true, status: 200 })
    })

    service.startServiceCommandExecutor()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    expect(child.kill).toHaveBeenCalledWith('SIGKILL')
    expect(resultBodies()).toEqual([
      {
        url: expect.stringContaining('/ipc/commands/unpriv-timeout/result'),
        body: {
          status: 'failed',
          result: { error: 'Command timed out after 2 seconds' },
        },
      },
    ])
  })

  it('handles command failures and IPC response failure modes', async () => {
    setPlatform('win32')
    mocks.execFileSync.mockImplementation((command: string) => {
      if (command === 'rundll32.exe') throw new Error('lock unavailable')
      if (command === 'taskkill') return 'SUCCESS'
      throw new Error('service missing')
    })
    mocks.spawn.mockImplementationOnce(() => {
      throw new Error('spawn failed')
    })
    mocks.notificationCtor.mockImplementationOnce(() => {
      throw new Error('no notifications')
    })
    const commands = [
      { command_id: 'lock-fail', command_type: 'lock_screen', payload: {} },
      { command_id: 'start-fail', command_type: 'start_program', payload: { path: '/bad' } },
      { command_id: 'stop-ok', command_type: 'stop_program', payload: { data: { pid: 7 } } },
      { command_id: 'notify-fail', command_type: 'notify_user', payload: { message: 'still ok' } },
    ]
    let pendingMode: 'commands' | '401' | '500' | 'reject' = 'commands'
    mocks.fetch.mockImplementation((url: string) => {
      if (String(url).endsWith('/ipc/commands/pending')) {
        if (pendingMode === '401') return Promise.resolve({ ok: false, status: 401 })
        if (pendingMode === '500') return Promise.resolve({ ok: false, status: 500 })
        if (pendingMode === 'reject') return Promise.reject(new Error('ipc down'))
        return Promise.resolve({ ok: true, status: 200, json: async () => commands })
      }
      return Promise.resolve({ ok: true, status: 200 })
    })
    mocks.runWindowsElevationOp.mockResolvedValue({ ok: true })

    service.startServiceCommandExecutor()
    await flushPromises()

    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Lock screen failed: Error: lock unavailable',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Start program failed: Error: spawn failed',
    )
    expect(
      mocks.fetch.mock.calls.some(
        ([url, init]) =>
          String(url).includes('/lock-fail/result') &&
          String((init as RequestInit).body).includes('"status":"failed"'),
      ),
    ).toBe(true)

    pendingMode = '401'
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'agent',
      'Agent IPC rejected the app token (401); restart the HomepotAgent service so it picks up the current agent config',
    )
    const errorCountAfterAuth = mocks.recordAppEvent.mock.calls.filter(
      ([level]) => level === 'error',
    ).length
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(mocks.recordAppEvent.mock.calls.filter(([level]) => level === 'error').length).toBe(
      errorCountAfterAuth,
    )

    pendingMode = '500'
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()

    pendingMode = 'reject'
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    for (let attempt = 0; attempt < 5; attempt += 1) {
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()
    }
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'HomepotAgent service stopped unexpectedly; treating as remote unpair',
    )
  })

  it('runs unpair cleanup after the service stops and ignores duplicate handling', async () => {
    setPlatform('win32')
    mocks.execFileSync.mockImplementation(() => {
      throw new Error('stopped')
    })
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) =>
        candidate === mocks.paths.AGENT_DIR ||
        candidate === `${mocks.paths.CREDENTIALS_DIR}/credentials.json`,
    )
    mocks.fetch.mockRejectedValue(new Error('ipc down'))
    const notifyDeviceUnpaired = vi.fn()
    service.configureAgentService({ writeAgentConfig: vi.fn(), notifyDeviceUnpaired })

    service.startServiceCommandExecutor()
    await flushPromises()
    for (let attempt = 0; attempt < 5; attempt += 1) {
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()
    }
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'HomepotAgent service stopped; running unpair cleanup',
    )
    expect(mocks.fs.rmSync).toHaveBeenCalledWith(mocks.paths.AGENT_DIR, {
      recursive: true,
      force: true,
    })
    expect(mocks.fs.rmSync).toHaveBeenCalledWith(
      `${mocks.paths.CREDENTIALS_DIR}/credentials.json`,
      { force: true },
    )
    expect(notifyDeviceUnpaired).toHaveBeenCalledTimes(1)
  })

  it('resumes the child agent when the service stops but credentials remain', async () => {
    setPlatform('win32')
    mocks.execFileSync.mockImplementation(() => {
      throw new Error('stopped')
    })
    mocks.fetch.mockRejectedValue(new Error('ipc down'))
    mocks.readCredentialsFile.mockReturnValue({
      device_id: 'dev-1',
      api_key: 'key-1',
      enrollment_method: 'self-enrolled',
    })
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) => candidate === `${mocks.paths.AGENT_DIR}/agent-config.json`,
    )
    const resumeChildAgent = vi.fn()
    const notifyDeviceUnpaired = vi.fn()
    service.configureAgentService({ writeAgentConfig: vi.fn(), notifyDeviceUnpaired, resumeChildAgent })

    service.startServiceCommandExecutor()
    await flushPromises()
    for (let attempt = 0; attempt < 5; attempt += 1) {
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()
    }
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Agent service stopped but device credentials remain; resuming child agent',
    )
    expect(resumeChildAgent).toHaveBeenCalledTimes(1)
    expect(notifyDeviceUnpaired).not.toHaveBeenCalled()
    expect(mocks.fs.rmSync).not.toHaveBeenCalledWith(mocks.paths.AGENT_DIR, expect.anything())
  })

  it('runs unpair cleanup when credentials remain but the service config is gone', async () => {
    setPlatform('win32')
    mocks.execFileSync.mockImplementation(() => {
      throw new Error('stopped')
    })
    mocks.fetch.mockRejectedValue(new Error('ipc down'))
    mocks.readCredentialsFile.mockReturnValue({
      device_id: 'dev-1',
      api_key: 'key-1',
      enrollment_method: 'self-enrolled',
    })
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) => candidate === mocks.paths.AGENT_DIR,
    )
    const resumeChildAgent = vi.fn()
    const notifyDeviceUnpaired = vi.fn()
    service.configureAgentService({
      writeAgentConfig: vi.fn(),
      notifyDeviceUnpaired,
      resumeChildAgent,
    })

    service.startServiceCommandExecutor()
    await flushPromises()
    for (let attempt = 0; attempt < 5; attempt += 1) {
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()
    }
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'HomepotAgent service stopped; running unpair cleanup',
    )
    expect(resumeChildAgent).not.toHaveBeenCalled()
    expect(notifyDeviceUnpaired).toHaveBeenCalledTimes(1)
    expect(mocks.fs.rmSync).toHaveBeenCalledWith(mocks.paths.AGENT_DIR, {
      recursive: true,
      force: true,
    })
  })

  it('mints a token and sets the abort header when calling agent IPC', async () => {
    mocks.fs.readFileSync.mockImplementationOnce(() => {
      throw new Error('missing')
    })
    service.startServiceCommandExecutor()
    await flushPromises()
    expect(mocks.fetch).toHaveBeenCalledWith(
      'http://127.0.0.1:8765/ipc/commands/pending',
      expect.objectContaining({
        headers: { 'X-Agent-Token': 'minted-token' },
        signal: expect.any(AbortSignal),
      }),
    )
  })
})

describe('agentService install, remove, and update hooks', () => {
  it('handles every ensureAgentService precondition and install outcome', async () => {
    setPlatform('aix')
    expect(await service.ensureAgentService()).toEqual({
      installed: false,
      reason: 'only available on Windows, macOS, and Linux',
    })

    setPlatform('win32')
    mocks.execFileSync.mockReturnValueOnce('STATE : 4 RUNNING')
    expect(await service.ensureAgentService()).toEqual({ installed: true, reason: null })

    mocks.execFileSync.mockImplementation(() => {
      throw new Error('absent')
    })
    mocks.app.isPackaged = false
    expect(await service.ensureAgentService()).toEqual({
      installed: false,
      reason: 'only packaged builds ship the service binary',
    })

    mocks.app.isPackaged = true
    expect(await service.ensureAgentService()).toEqual({
      installed: false,
      reason: 'the agent service binaries are missing from this build',
    })

    mocks.packagedBinary.mockImplementation((name: string) => `/resources/bin/${name}`)
    mocks.managedElevationStatus.mockReturnValueOnce({ provisioned: false })
    expect(await service.ensureAgentService()).toEqual({
      installed: false,
      reason: 'managed elevation is not provisioned (Manage device)',
    })

    const writeAgentConfig = vi.fn((): string | null => null)
    service.configureAgentService({ writeAgentConfig, notifyDeviceUnpaired: vi.fn() })
    expect(await service.ensureAgentService()).toEqual({
      installed: false,
      reason: 'the agent config could not be written',
    })

    writeAgentConfig.mockReturnValue('/config.json')
    mocks.runWindowsElevationOp.mockResolvedValueOnce({
      ok: false,
      error: '',
      stderr: '',
      stdout: '',
    })
    expect(await service.ensureAgentService()).toEqual({
      installed: false,
      reason: 'unknown error',
    })

    mocks.runWindowsElevationOp.mockResolvedValueOnce({
      ok: false,
      error: 'denied',
      stderr: '',
      stdout: '',
    })
    expect(await service.ensureAgentService()).toEqual({
      installed: false,
      reason: 'denied',
    })

    mocks.runWindowsElevationOp.mockResolvedValueOnce({ ok: true })
    expect(await service.ensureAgentService()).toEqual({ installed: true, reason: null })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Installed the HomepotAgent service; the agent now starts at boot, before login',
    )
  })

  it('removes the service, reports failures, and stops the executor', async () => {
    expect(await service.removeAgentService()).toBe(false)

    setPlatform('win32')
    mocks.execFileSync.mockImplementation(() => {
      throw new Error('absent')
    })
    expect(await service.removeAgentService()).toBe(false)

    mocks.execFileSync.mockReturnValue('STATE : 4 RUNNING')
    mocks.packagedBinary.mockImplementation((name: string) => `/resources/bin/${name}`)
    mocks.runWindowsElevationOp.mockResolvedValueOnce({
      ok: false,
      error: '',
      stderr: 'stop failed',
      stdout: '',
    })
    expect(await service.removeAgentService()).toBe(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Agent service removal failed: stop failed',
    )

    service.startServiceCommandExecutor()
    await flushPromises()
    mocks.runWindowsElevationOp.mockResolvedValueOnce({ ok: true })
    expect(await service.removeAgentService()).toBe(true)
    expect(mocks.runWindowsElevationOp).toHaveBeenLastCalledWith(
      'uninstall-agent-service',
      JSON.stringify({ service_binary: '/resources/bin/homepot-agent-service' }),
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Removed the HomepotAgent service',
    )
  })

  it('stops the service for updates with delay and handles failures', async () => {
    await expect(service.stopAgentServiceForUpdate()).resolves.toBeUndefined()

    setPlatform('win32')
    mocks.execFileSync.mockImplementation(() => {
      throw new Error('absent')
    })
    await expect(service.stopAgentServiceForUpdate()).resolves.toBeUndefined()

    mocks.execFileSync.mockReturnValue('STATE : 4 RUNNING')
    mocks.runWindowsElevationOp.mockResolvedValueOnce({
      ok: false,
      error: 'not allowed',
    })
    const failed = service.stopAgentServiceForUpdate()
    await vi.advanceTimersByTimeAsync(1500)
    await failed
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Could not stop the HomepotAgent service before update: not allowed',
    )

    mocks.runWindowsElevationOp.mockResolvedValueOnce({ ok: true })
    const succeeded = service.stopAgentServiceForUpdate()
    await vi.advanceTimersByTimeAsync(1500)
    await succeeded
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Stopped the HomepotAgent service for update',
    )

    mocks.runWindowsElevationOp.mockRejectedValueOnce(new Error('ipc broke'))
    const threw = service.stopAgentServiceForUpdate()
    await vi.advanceTimersByTimeAsync(1500)
    await threw
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Could not stop the HomepotAgent service before update: Error: ipc broke',
    )
  })

  it('suppresses unpair detection while an update is in progress', async () => {
    setPlatform('win32')
    mocks.execFileSync.mockImplementation(() => {
      throw new Error('stopped')
    })
    mocks.fetch.mockRejectedValue(new Error('ipc down'))
    const notifyDeviceUnpaired = vi.fn()
    service.configureAgentService({ writeAgentConfig: vi.fn(), notifyDeviceUnpaired })
    service.markServiceUpdateInProgress()

    service.startServiceCommandExecutor()
    await flushPromises()
    for (let attempt = 0; attempt < 5; attempt += 1) {
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()
    }
    expect(notifyDeviceUnpaired).not.toHaveBeenCalled()
  })

  it('uses macOS app commands for lock and POSIX process stop', async () => {
    setPlatform('darwin')
    const killSpy = vi.spyOn(process, 'kill').mockReturnValue(true)
    try {
      mocks.fetch.mockImplementationOnce(() =>
        Promise.resolve({
          ok: true,
          status: 200,
          json: async () => [
            { command_id: 'lock-mac', command_type: 'lock_screen', payload: {} },
            { command_id: 'stop-mac', command_type: 'stop_program', payload: { pid: 55 } },
            { command_id: 'stop-name-mac', command_type: 'stop_program', payload: { name: 'app' } },
          ],
        }),
      )
      mocks.execFileSync.mockImplementation((command: string) => {
        if (command === 'pkill') throw new Error('no process')
        return ''
      })
      service.startServiceCommandExecutor()
      await flushPromises()
      expect(mocks.execFileSync).toHaveBeenCalledWith(
        'osascript',
        ['-e', expect.stringContaining('command down, control down')],
        expect.objectContaining({ stdio: 'ignore' }),
      )
      expect(killSpy).toHaveBeenCalledWith(55, 'SIGTERM')
      expect(mocks.execFileSync).toHaveBeenCalledWith(
        'pkill',
        ['-15', 'app'],
        expect.objectContaining({ stdio: 'ignore' }),
      )
    } finally {
      killSpy.mockRestore()
    }
  })
})

describe('agentService macOS LaunchDaemon mode', () => {
  const plistPath = '/Library/LaunchDaemons/com.homepot.agent.service.plist'

  it('queries launchd job state and plist installation state', () => {
    setPlatform('darwin')
    mocks.fs.existsSync.mockImplementation((candidate: string) => candidate === plistPath)
    expect(service.agentServiceInstalled()).toBe(true)

    mocks.execFileSync.mockReturnValueOnce('state = running\npid = 321\n')
    expect(service.agentServiceRunning(true)).toBe(true)
    mocks.execFileSync.mockReturnValueOnce('state = not running\nlast exit code = 0\n')
    expect(service.agentServiceRunning(true)).toBe(false)
    mocks.execFileSync.mockReturnValueOnce('state = spawn scheduled\nlast exit code = 43\n')
    expect(service.agentServiceRunning(true)).toBe(true)
    mocks.execFileSync.mockImplementationOnce(() => {
      throw new Error('not loaded')
    })
    expect(service.agentServiceRunning(true)).toBe(false)
    expect(mocks.execFileSync).toHaveBeenCalledWith(
      'launchctl',
      ['print', 'system/com.homepot.agent.service'],
      expect.objectContaining({ encoding: 'utf8' }),
    )
    mocks.fs.existsSync.mockReturnValue(false)
    expect(service.agentServiceInstalled()).toBe(false)
  })

  it('stages and installs the LaunchDaemon, removes it, stops it, and wakes it', async () => {
    setPlatform('darwin')
    mocks.fs.existsSync.mockImplementation((candidate: string) => candidate === plistPath)
    let daemonLoaded = false
    mocks.execFileSync.mockImplementation((command: string, args: string[]) => {
      if (command === 'launchctl' && args[0] === 'print') {
        if (!daemonLoaded) throw new Error('not loaded')
        return 'state = running\npid = 44\n'
      }
      return ''
    })
    mocks.packagedBinary.mockImplementation((name: string) =>
      name === 'homepot-agent'
        ? '/Applications/HOMEPOT Agent.app/Contents/Resources/bin/homepot-agent/homepot-agent'
        : null,
    )
    const writeAgentConfig = vi.fn(() => '/Users/test/.homepot/agent/agent-config.json')
    service.configureAgentService({ writeAgentConfig, notifyDeviceUnpaired: vi.fn() })

    const writeFileSync = mocks.fs.writeFileSync
    writeFileSync.mockClear()

    expect(await service.ensureAgentService()).toEqual({ installed: true, reason: null })
    expect(writeAgentConfig).toHaveBeenCalledWith({ serviceMode: true })
    const rendered = String(writeFileSync.mock.calls.at(-1)?.[1] ?? '')
    expect(rendered).toContain('<string>--service-supervisor</string>')
    expect(rendered).toContain(`${mocks.paths.AGENT_DIR}/agent-config.json`)
    expect(rendered).toContain('<key>KeepAlive</key>')
    expect(mocks.runPosixElevationOp).toHaveBeenCalledWith('install-agent-service', [
      `${mocks.paths.AGENT_DIR}/com.homepot.agent.service.plist`,
    ])
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Installed the HOMEPOT LaunchDaemon; the agent now starts at boot, before login',
    )

    mocks.runPosixElevationOp.mockResolvedValueOnce({ ok: true, stdout: '', stderr: '' })
    expect(await service.removeAgentService()).toBe(true)
    expect(mocks.runPosixElevationOp).toHaveBeenCalledWith('uninstall-agent-service')
    expect(mocks.recordAppEvent).toHaveBeenCalledWith('info', 'agent', 'Removed the HOMEPOT LaunchDaemon')

    daemonLoaded = true
    mocks.runPosixElevationOp.mockResolvedValueOnce({ ok: true, stdout: '', stderr: '' })
    await service.stopAgentServiceForUpdate()
    expect(mocks.runPosixElevationOp).toHaveBeenCalledWith('stop-agent-service')

    expect(service.wakeServiceAgent()).toBe(true)
    expect(mocks.execFileSync).toHaveBeenCalledWith(
      'sudo',
      ['-n', '/usr/local/homepot/homepot-ctl', 'wake-agent-service'],
      expect.objectContaining({ stdio: 'pipe' }),
    )
  })

  it('reports LaunchDaemon install, removal, wake, and staging failures', async () => {
    setPlatform('darwin')
    mocks.fs.existsSync.mockReturnValue(true)
    let daemonLoaded = false
    mocks.execFileSync.mockImplementation((command: string) => {
      if (command === 'launchctl' && !daemonLoaded) throw new Error('not loaded')
      return 'state = running\npid = 44\n'
    })
    mocks.packagedBinary.mockImplementation((name: string) =>
      name === 'homepot-agent'
        ? '/Applications/HOMEPOT Agent.app/Contents/Resources/bin/homepot-agent/homepot-agent'
        : null,
    )
    service.configureAgentService({
      writeAgentConfig: vi.fn(() => '/config.json'),
      notifyDeviceUnpaired: vi.fn(),
    })

    mocks.runPosixElevationOp.mockResolvedValueOnce({ ok: false, stderr: 'denied', stdout: '' })
    expect(await service.ensureAgentService()).toMatchObject({
      installed: false,
      reason: 'denied',
    })

    mocks.runPosixElevationOp.mockResolvedValueOnce({ ok: false, stderr: 'busy', stdout: '' })
    expect(await service.removeAgentService()).toBe(false)

    daemonLoaded = true
    mocks.runPosixElevationOp.mockResolvedValueOnce({ ok: false, error: 'stop denied' })
    await service.stopAgentServiceForUpdate()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Could not stop the HomepotAgent service before update: stop denied',
    )

    mocks.execFileSync.mockImplementation((command: string) => {
      if (command === 'sudo') throw new Error('sudo denied')
      return 'state = running\npid = 44\n'
    })
    expect(service.wakeServiceAgent()).toBe(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Could not wake the service-owned agent: Error: sudo denied',
    )

    mocks.fs.writeFileSync.mockImplementationOnce(() => {
      throw new Error('disk full')
    })
    mocks.execFileSync.mockImplementation(() => {
      throw new Error('not loaded')
    })
    expect(await service.ensureAgentService()).toEqual({
      installed: false,
      reason: 'disk full',
    })
  })
})

describe('agentService Linux systemd mode', () => {
  const unitPath = '/etc/systemd/system/com.homepot.agent.service'

  it('queries systemd unit state and unit installation state', () => {
    setPlatform('linux')
    mocks.fs.existsSync.mockImplementation((candidate: string) => candidate === unitPath)
    expect(service.agentServiceInstalled()).toBe(true)

    mocks.execFileSync.mockReturnValueOnce('active\n')
    expect(service.agentServiceRunning(true)).toBe(true)
    mocks.execFileSync.mockReturnValueOnce('inactive\n')
    expect(service.agentServiceRunning(true)).toBe(false)
    mocks.execFileSync.mockImplementationOnce(() => {
      const error = Object.assign(new Error('inactive'), { stdout: 'failed\n' })
      throw error
    })
    expect(service.agentServiceRunning(true)).toBe(false)
    mocks.execFileSync.mockImplementationOnce(() => {
      const error = Object.assign(new Error('missing'), { code: 'ENOENT' })
      throw error
    })
    expect(service.agentServiceRunning(true)).toBe(false)
    expect(mocks.execFileSync).toHaveBeenCalledWith(
      'systemctl',
      ['is-active', 'com.homepot.agent.service'],
      expect.objectContaining({ encoding: 'utf8' }),
    )
    mocks.fs.existsSync.mockReturnValue(false)
    expect(service.agentServiceInstalled()).toBe(false)
  })

  it('stages and installs the systemd unit, removes it, stops it, and wakes it', async () => {
    setPlatform('linux')
    mocks.fs.existsSync.mockImplementation((candidate: string) => candidate === unitPath)
    let serviceActive = false
    mocks.execFileSync.mockImplementation((command: string) => {
      if (command === 'systemctl') {
        if (!serviceActive) {
          const error = Object.assign(new Error('inactive'), { stdout: 'inactive\n' })
          throw error
        }
        return 'active\n'
      }
      return ''
    })
    mocks.packagedBinary.mockImplementation((name: string) =>
      name === 'homepot-agent'
        ? '/resources/bin/homepot-agent/homepot-agent'
        : null,
    )
    const writeAgentConfig = vi.fn(() => '/home/tester/.homepot/agent/agent-config.json')
    service.configureAgentService({
      writeAgentConfig,
      notifyDeviceUnpaired: vi.fn(),
      resumeChildAgent: vi.fn(),
    })

    const writeFileSync = mocks.fs.writeFileSync
    writeFileSync.mockClear()

    expect(await service.ensureAgentService()).toEqual({ installed: true, reason: null })
    const rendered = String(writeFileSync.mock.calls.at(-1)?.[1] ?? '')
    expect(rendered).toContain('[Unit]')
    expect(rendered).toContain(
      'ExecStart=/usr/local/homepot/agent-bin/homepot-agent --service-supervisor',
    )
    expect(rendered).toContain(
      `HOMEPOT_AGENT_CONFIG=${mocks.paths.AGENT_DIR}/agent-config.json`,
    )
    expect(rendered).toContain('Restart=on-failure')
    expect(rendered).toContain('WantedBy=multi-user.target')
    expect(mocks.runPosixElevationOp).toHaveBeenCalledWith('install-agent-service', [
      `${mocks.paths.AGENT_DIR}/com.homepot.agent.service.unit`,
      '/resources/bin/homepot-agent/homepot-agent',
    ])
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Installed the HOMEPOT systemd service; the agent now starts at boot, before login',
    )

    mocks.runPosixElevationOp.mockResolvedValueOnce({ ok: true, stdout: '', stderr: '' })
    expect(await service.removeAgentService()).toBe(true)
    expect(mocks.runPosixElevationOp).toHaveBeenCalledWith('uninstall-agent-service')
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Removed the HOMEPOT systemd service',
    )

    serviceActive = true
    mocks.runPosixElevationOp.mockResolvedValueOnce({ ok: true, stdout: '', stderr: '' })
    await service.stopAgentServiceForUpdate()
    expect(mocks.runPosixElevationOp).toHaveBeenCalledWith('stop-agent-service')

    expect(service.wakeServiceAgent()).toBe(true)
    expect(mocks.execFileSync).toHaveBeenCalledWith(
      'sudo',
      ['-n', '/usr/local/homepot/homepot-ctl', 'wake-agent-service'],
      expect.objectContaining({ stdio: 'pipe' }),
    )
  })

  it('reports Linux systemd install and staging failures', async () => {
    setPlatform('linux')
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.execFileSync.mockImplementation(() => {
      const error = Object.assign(new Error('inactive'), { stdout: 'inactive\n' })
      throw error
    })
    mocks.packagedBinary.mockImplementation((name: string) =>
      name === 'homepot-agent'
        ? '/resources/bin/homepot-agent/homepot-agent'
        : null,
    )
    service.configureAgentService({
      writeAgentConfig: vi.fn(() => '/config.json'),
      notifyDeviceUnpaired: vi.fn(),
      resumeChildAgent: vi.fn(),
    })

    mocks.runPosixElevationOp.mockResolvedValueOnce({ ok: false, stderr: 'denied', stdout: '' })
    expect(await service.ensureAgentService()).toMatchObject({
      installed: false,
      reason: 'denied',
    })

    mocks.runPosixElevationOp.mockResolvedValueOnce({ ok: true, stdout: '', stderr: '' })
    expect(await service.removeAgentService()).toBe(true)

    mocks.fs.writeFileSync.mockImplementationOnce(() => {
      throw new Error('disk full')
    })
    expect(await service.ensureAgentService()).toEqual({
      installed: false,
      reason: 'disk full',
    })
  })
})
