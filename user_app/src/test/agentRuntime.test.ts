import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import path from 'node:path'

const mocks = vi.hoisted(() => ({
  app: { getVersion: vi.fn() },
  notificationCtor: vi.fn(),
  notificationShow: vi.fn(),
  fs: {
    existsSync: vi.fn(),
    mkdirSync: vi.fn(),
    writeFileSync: vi.fn(),
    copyFileSync: vi.fn(),
    chmodSync: vi.fn(),
    rmSync: vi.fn(),
    readdirSync: vi.fn(),
    unlinkSync: vi.fn(),
  },
  spawn: vi.fn(),
  supervisor: {
    markIntentionalStop: vi.fn(),
    resetIntentionalStop: vi.fn(),
    resetCrashLoop: vi.fn(),
    onExit: vi.fn(),
  },
  paths: {
    AGENT_ROOT: '/machine/homepot',
    CREDENTIALS_DIR: '/home/tester/.homepot',
    AGENT_DIR: '/machine/homepot/agent',
    AGENT_CONFIG_FILE: '/machine/homepot/agent/agent-config.json',
    EMULATOR_DIR: '/home/tester/.homepot/emulators',
  },
  recordAppEvent: vi.fn(),
  safeError: vi.fn(),
  safeLog: vi.fn(),
  findPython: vi.fn(),
  getProjectRoot: vi.fn(),
  packagedBinary: vi.fn(),
  agentServiceRunning: vi.fn(),
  ensureAgentService: vi.fn(),
  readOrCreateAgentIpcToken: vi.fn(),
  startServiceCommandExecutor: vi.fn(),
  wakeServiceAgent: vi.fn(),
  readCredentialsFile: vi.fn(),
  ensureCredentialsDir: vi.fn(),
  resolveBackendUrl: vi.fn(),
  appendDeviceLog: vi.fn(),
  deviceLogFile: vi.fn(),
  decodeNotifyMarker: vi.fn(),
  cleanShutdownMarkerPath: vi.fn(),
  writeCleanShutdownMarker: vi.fn(),
  runOneShotUpdate: vi.fn(),
  runRollback: vi.fn(),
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
  default: { spawn: (...args: unknown[]) => mocks.spawn(...args) },
  spawn: (...args: unknown[]) => mocks.spawn(...args),
}))

vi.mock('../../electron/agentSupervisor', () => ({
  AgentSupervisor: class {
    markIntentionalStop() {
      return mocks.supervisor.markIntentionalStop()
    }
    resetIntentionalStop() {
      return mocks.supervisor.resetIntentionalStop()
    }
    resetCrashLoop() {
      return mocks.supervisor.resetCrashLoop()
    }
    onExit() {
      return mocks.supervisor.onExit()
    }
  },
  AGENT_SHUTDOWN_GRACE_MS: 35000,
}))

vi.mock('../../electron/agentLifecycle', () => ({
  cleanShutdownMarkerPath: (...args: unknown[]) => mocks.cleanShutdownMarkerPath(...args),
  writeCleanShutdownMarker: (...args: unknown[]) => mocks.writeCleanShutdownMarker(...args),
}))

vi.mock('../../electron/appLog', () => ({
  recordAppEvent: (...args: unknown[]) => mocks.recordAppEvent(...args),
  safeError: (...args: unknown[]) => mocks.safeError(...args),
  safeLog: (...args: unknown[]) => mocks.safeLog(...args),
}))

vi.mock('../../electron/appPaths', () => ({
  findPython: (...args: unknown[]) => mocks.findPython(...args),
  getProjectRoot: (...args: unknown[]) => mocks.getProjectRoot(...args),
  packagedBinary: (...args: unknown[]) => mocks.packagedBinary(...args),
}))

vi.mock('../../electron/agentService', () => ({
  agentServiceRunning: (...args: unknown[]) => mocks.agentServiceRunning(...args),
  ensureAgentService: (...args: unknown[]) => mocks.ensureAgentService(...args),
  AGENT_IPC_HOST: '127.0.0.1',
  AGENT_IPC_PORT: 8765,
  readOrCreateAgentIpcToken: (...args: unknown[]) => mocks.readOrCreateAgentIpcToken(...args),
  startServiceCommandExecutor: (...args: unknown[]) => mocks.startServiceCommandExecutor(...args),
  wakeServiceAgent: () => mocks.wakeServiceAgent(),
}))

vi.mock('../../electron/credentials', () => ({
  get AGENT_CONFIG_FILE() {
    return mocks.paths.AGENT_CONFIG_FILE
  },
  get AGENT_DIR() {
    return mocks.paths.AGENT_DIR
  },
  get AGENT_ROOT() {
    return mocks.paths.AGENT_ROOT
  },
  get CREDENTIALS_DIR() {
    return mocks.paths.CREDENTIALS_DIR
  },
  get EMULATOR_DIR() {
    return mocks.paths.EMULATOR_DIR
  },
  ensureCredentialsDir: (...args: unknown[]) => mocks.ensureCredentialsDir(...args),
  readCredentialsFile: (...args: unknown[]) => mocks.readCredentialsFile(...args),
  resolveBackendUrl: (...args: unknown[]) => mocks.resolveBackendUrl(...args),
}))

vi.mock('../../electron/deviceLogs', () => ({
  appendDeviceLog: (...args: unknown[]) => mocks.appendDeviceLog(...args),
  deviceLogFile: (...args: unknown[]) => mocks.deviceLogFile(...args),
}))

vi.mock('../../electron/notifyMarker', () => ({
  NOTIFY_USER_MARKER: '__NOTIFY__',
  decodeNotifyMarker: (...args: unknown[]) => mocks.decodeNotifyMarker(...args),
}))

vi.mock('../../electron/updater', () => ({
  runOneShotUpdate: (...args: unknown[]) => mocks.runOneShotUpdate(...args),
  runRollback: (...args: unknown[]) => mocks.runRollback(...args),
}))

interface FakeChild {
  pid: number
  killed: boolean
  kill: ReturnType<typeof vi.fn>
  unref: ReturnType<typeof vi.fn>
  stdoutHandlers: Record<string, (data: Buffer) => void>
  stderrHandlers: Record<string, (data: Buffer) => void>
  handlers: Record<string, (...args: unknown[]) => void>
  emitStdout: (text: string) => void
  emitStderr: (text: string) => void
  emit: (event: string, ...args: unknown[]) => void
}

interface RuntimeModule {
  configureAgentRuntime: (hooks: { notifyDeviceUnpaired: () => void }) => void
  getAgentProcessPid: () => number | null
  getAgentLocalHealth: (now?: number) => {
    status: string
    healthy: boolean
    lastHeartbeatAt: string | null
    pid: number | null
  }
  isAgentChildRunning: () => boolean
  resetAgentCrashLoop: () => void
  migrateAgentConfigToMachineRoot: () => void
  writeAgentConfig: (options?: { serviceMode?: boolean }) => string | null
  startAgentProcess: () => boolean
  killAgent: () => void
  startDeviceAgentIfProvisioned: () => Promise<void>
  startAgentHangWatcher: () => void
  wakeAgent: (reason: string) => boolean
  handleSystemSuspend: () => void
  handleSystemResume: () => void
}

let createdChildren: FakeChild[] = []
let nextPid = 100

function createChild(options: { killed?: boolean; killThrows?: boolean } = {}): FakeChild {
  const stdoutHandlers: Record<string, (data: Buffer) => void> = {}
  const stderrHandlers: Record<string, (data: Buffer) => void> = {}
  const handlers: Record<string, (...args: unknown[]) => void> = {}
  const child: FakeChild = {
    pid: nextPid++,
    killed: options.killed ?? false,
    kill: vi.fn(() => {
      if (options.killThrows) throw new Error('kill failed')
      return true
    }),
    unref: vi.fn(),
    stdoutHandlers,
    stderrHandlers,
    handlers,
    emitStdout(text: string) {
      stdoutHandlers.data?.(Buffer.from(text))
    },
    emitStderr(text: string) {
      stderrHandlers.data?.(Buffer.from(text))
    },
    emit(event: string, ...args: unknown[]) {
      handlers[event]?.(...args)
    },
  }
  Object.defineProperty(child, 'stdout', {
    value: {
      on: (event: string, callback: (data: Buffer) => void) => {
        stdoutHandlers[event] = callback
      },
    },
  })
  Object.defineProperty(child, 'stderr', {
    value: {
      on: (event: string, callback: (data: Buffer) => void) => {
        stderrHandlers[event] = callback
      },
    },
  })
  Object.defineProperty(child, 'on', {
    value: (event: string, callback: (...args: unknown[]) => void) => {
      handlers[event] = callback
    },
  })
  createdChildren.push(child)
  return child
}

let runtime: RuntimeModule

function setCreds(creds: Record<string, string>): void {
  mocks.readCredentialsFile.mockReturnValue(creds)
}

beforeEach(async () => {
  vi.useFakeTimers()
  vi.resetAllMocks()
  createdChildren = []
  nextPid = 100
  mocks.paths.AGENT_ROOT = '/machine/homepot'
  mocks.paths.CREDENTIALS_DIR = '/home/tester/.homepot'
  mocks.paths.AGENT_DIR = '/machine/homepot/agent'
  mocks.paths.AGENT_CONFIG_FILE = '/machine/homepot/agent/agent-config.json'
  mocks.paths.EMULATOR_DIR = '/home/tester/.homepot/emulators'
  mocks.app.getVersion.mockReturnValue('0.3.66')
  mocks.fs.existsSync.mockReturnValue(false)
  mocks.fs.readdirSync.mockReturnValue([])
  mocks.findPython.mockReturnValue('python3')
  mocks.getProjectRoot.mockReturnValue('/repo')
  mocks.packagedBinary.mockReturnValue(null)
  mocks.agentServiceRunning.mockReturnValue(false)
  mocks.ensureAgentService.mockResolvedValue({ installed: true, reason: null })
  mocks.readOrCreateAgentIpcToken.mockReturnValue('token-1')
  mocks.readCredentialsFile.mockReturnValue({})
  mocks.resolveBackendUrl.mockImplementation((creds: Record<string, string>) => {
    return creds.backend_url || 'http://localhost:8000'
  })
  mocks.deviceLogFile.mockReturnValue('/logs/agent.log')
  mocks.decodeNotifyMarker.mockReturnValue(null)
  mocks.cleanShutdownMarkerPath.mockReturnValue('/marker/clean-shutdown.marker')
  mocks.supervisor.onExit.mockReturnValue({ kind: 'intentional' })
  mocks.spawn.mockImplementation(() => createChild())
  vi.resetModules()
  runtime = (await import('../../electron/agentRuntime')) as RuntimeModule
})

afterEach(() => {
  vi.useRealTimers()
})

describe('agentRuntime configuration', () => {
  it('writes minimal and full agent configs and handles missing credentials', () => {
    expect(runtime.writeAgentConfig()).toBeNull()

    setCreds({ device_id: 'dev-1', api_key: 'key-1' })
    expect(runtime.writeAgentConfig()).toBe(mocks.paths.AGENT_CONFIG_FILE)
    expect(mocks.ensureCredentialsDir).toHaveBeenCalledTimes(1)
    expect(mocks.fs.mkdirSync).toHaveBeenCalledWith(mocks.paths.AGENT_DIR, {
      recursive: true,
      mode: 0o700,
    })
    expect(JSON.parse(mocks.fs.writeFileSync.mock.calls[0][1] as string)).toEqual({
      backend_url: 'http://localhost:8000',
      device_id: 'dev-1',
      api_key: 'key-1',
      site_id: '',
      device_name: '',
      device_type: 'pos_terminal',
      os_details: expect.any(String),
      app_version: '0.3.66',
      ipc_enabled: false,
      ipc_host: '127.0.0.1',
      ipc_port: 8765,
      ipc_token: 'token-1',
      command_consumer: 'ipc',
    })

    mocks.fs.mkdirSync.mockReset()
    mocks.fs.existsSync.mockReturnValue(true)
    setCreds({
      device_id: 'dev-2',
      api_key: 'key-2',
      site_id: 'site-2',
      device_name: 'POS',
      device_type: 'phone',
      device_os: 'android',
      backend_url: 'https://backend.example',
    })
    expect(runtime.writeAgentConfig({ serviceMode: true })).toBe(mocks.paths.AGENT_CONFIG_FILE)
    expect(mocks.fs.mkdirSync).not.toHaveBeenCalled()
    expect(JSON.parse(mocks.fs.writeFileSync.mock.calls.at(-1)?.[1] as string)).toMatchObject({
      backend_url: 'https://backend.example',
      site_id: 'site-2',
      device_name: 'POS',
      device_type: 'phone',
      os_details: 'android',
      ipc_enabled: true,
      command_consumer: 'app',
    })

    mocks.agentServiceRunning.mockReturnValue(true)
    runtime.writeAgentConfig()
    expect(JSON.parse(mocks.fs.writeFileSync.mock.calls.at(-1)?.[1] as string)).toMatchObject({
      ipc_enabled: true,
      command_consumer: 'app',
    })
  })

  it('migrates legacy agent configs only when needed and reports errors', () => {
    mocks.paths.AGENT_ROOT = mocks.paths.CREDENTIALS_DIR
    runtime.migrateAgentConfigToMachineRoot()
    expect(mocks.fs.copyFileSync).not.toHaveBeenCalled()

    mocks.paths.AGENT_ROOT = '/machine/homepot'
    mocks.fs.existsSync.mockReturnValueOnce(true)
    runtime.migrateAgentConfigToMachineRoot()
    expect(mocks.fs.copyFileSync).not.toHaveBeenCalled()

    mocks.fs.existsSync.mockReturnValueOnce(false).mockReturnValueOnce(true)
    runtime.migrateAgentConfigToMachineRoot()
    expect(mocks.fs.copyFileSync).toHaveBeenCalledWith(
      path.join(mocks.paths.CREDENTIALS_DIR, 'agent', 'agent-config.json'),
      mocks.paths.AGENT_CONFIG_FILE,
    )
    expect(mocks.fs.chmodSync).toHaveBeenCalledWith(mocks.paths.AGENT_CONFIG_FILE, 0o600)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'settings',
      'Migrated agent identity to the machine-wide location',
    )

    mocks.recordAppEvent.mockClear()
    mocks.fs.existsSync.mockReturnValueOnce(false).mockReturnValueOnce(true)
    mocks.fs.copyFileSync.mockImplementationOnce(() => {
      throw new Error('copy failed')
    })
    runtime.migrateAgentConfigToMachineRoot()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'settings',
      'Failed to migrate agent identity: Error: copy failed',
    )
  })

  it('delegates allowed settings to the configured hooks and exposes helper state', () => {
    const hooks = { notifyDeviceUnpaired: vi.fn() }
    runtime.configureAgentRuntime(hooks)
    expect(runtime.getAgentProcessPid()).toBeNull()
    expect(runtime.isAgentChildRunning()).toBe(false)
    expect(runtime.getAgentLocalHealth()).toEqual({
      status: 'stopped',
      healthy: false,
      lastHeartbeatAt: null,
      pid: null,
    })
    runtime.resetAgentCrashLoop()
    expect(mocks.supervisor.resetCrashLoop).toHaveBeenCalledTimes(1)
  })
})

describe('agent child lifecycle', () => {
  it('reports local agent health independently of backend connectivity', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(true)
    runtime.startAgentProcess()
    const child = createdChildren[0]
    expect(runtime.getAgentLocalHealth()).toMatchObject({
      status: 'starting',
      healthy: false,
      pid: 100,
    })
    child.emitStdout('__HOMEPOT_AGENT_ALIVE__')
    expect(runtime.getAgentLocalHealth()).toMatchObject({
      status: 'healthy',
      healthy: true,
      pid: 100,
    })
    expect(runtime.getAgentLocalHealth(Date.now() + 61_000)).toMatchObject({
      status: 'restarting',
      healthy: false,
    })
    child.emit('exit', 0)
    expect(runtime.getAgentLocalHealth()).toMatchObject({
      status: 'stopped',
      healthy: false,
      pid: null,
    })
  })

  it('spawns the Python agent and handles stdout, stderr, and process errors', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.decodeNotifyMarker
      .mockReturnValueOnce({ title: 'Notice', message: 'Hello' })
      .mockReturnValueOnce(null)

    expect(runtime.startAgentProcess()).toBe(true)
    expect(runtime.startAgentProcess()).toBe(true)
    expect(mocks.spawn).toHaveBeenCalledTimes(1)
    expect(mocks.spawn).toHaveBeenCalledWith(
      'python3',
      ['-u', '-m', 'homepot.agent.real_device_agent'],
      expect.objectContaining({
        cwd: '/repo',
        env: expect.objectContaining({
          PYTHONPATH: '/repo/backend/src',
          HOMEPOT_AGENT_CONFIG: mocks.paths.AGENT_CONFIG_FILE,
          HOMEPOT_AGENT_HEARTBEAT: '1',
        }),
      }),
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith('info', 'agent', 'Device agent started')
    expect(runtime.getAgentProcessPid()).toBe(100)
    expect(runtime.isAgentChildRunning()).toBe(true)
    expect(mocks.supervisor.resetIntentionalStop).toHaveBeenCalledTimes(1)

    const child = createdChildren[0]
    child.emitStdout(
      [
        '__HOMEPOT_AGENT_ALIVE__',
        '__HOMEPOT_UPDATE_APP__ cmd-update',
        '__HOMEPOT_ROLLBACK_APP__ cmd-rollback',
        '__NOTIFY__ payload-1',
        '__NOTIFY__ bad-payload',
        'regular output',
      ].join('\n'),
    )
    expect(mocks.runOneShotUpdate).toHaveBeenCalledWith('cmd-update')
    expect(mocks.runRollback).toHaveBeenCalledWith('cmd-rollback')
    expect(mocks.notificationCtor).toHaveBeenCalledWith({
      title: 'Notice',
      body: 'Hello',
      timeoutType: 'never',
    })
    expect(mocks.notificationShow).toHaveBeenCalledTimes(1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'agent',
      'Malformed notify_user marker from agent',
    )
    expect(mocks.safeLog).toHaveBeenCalledWith('[agent] regular output')
    expect(mocks.appendDeviceLog).toHaveBeenCalledWith('/logs/agent.log', 'agent', 'regular output')

    mocks.notificationCtor.mockImplementationOnce(() => {
      throw new Error('notifications unavailable')
    })
    mocks.decodeNotifyMarker.mockReturnValueOnce({ title: 'Ignored', message: 'Toast' })
    child.emitStdout('__NOTIFY__ payload-2')
    expect(mocks.notificationShow).toHaveBeenCalledTimes(1)

    child.emitStderr('stderr line\n\n')
    expect(mocks.safeError).toHaveBeenCalledWith('[agent:err] stderr line')
    expect(mocks.appendDeviceLog).toHaveBeenCalledWith(
      '/logs/agent.log',
      'agent:err',
      'stderr line',
    )

    child.emit('error', new Error('spawn failed'))
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'agent',
      'Device agent process error: spawn failed',
    )
  })

  it('uses a packaged binary when available and errors when config is missing', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: '' })
    mocks.packagedBinary.mockReturnValue('/bin/homepot-agent')
    expect(runtime.startAgentProcess()).toBe(true)
    expect(mocks.spawn).toHaveBeenCalledWith(
      '/bin/homepot-agent',
      [],
      expect.objectContaining({
        env: expect.objectContaining({ HOMEPOT_AGENT_CONFIG: mocks.paths.AGENT_CONFIG_FILE }),
      }),
    )

    setCreds({})
    expect(runtime.startAgentProcess()).toBe(false)
  })

  it('uses the service command executor instead of spawning under the service', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1' })
    mocks.agentServiceRunning.mockReturnValue(true)
    expect(runtime.startAgentProcess()).toBe(true)
    expect(mocks.spawn).not.toHaveBeenCalled()
    expect(mocks.startServiceCommandExecutor).toHaveBeenCalledTimes(1)
  })

  it('restarts on request and reports exit codes, ignoring stale children', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(true)
    runtime.startAgentProcess()
    const first = createdChildren[0]
    first.emit('exit', 42)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Device agent restarted on request',
    )
    expect(mocks.supervisor.resetCrashLoop).toHaveBeenCalled()
    expect(createdChildren).toHaveLength(2)

    const second = createdChildren[1]
    first.emit('exit', 1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'agent',
      'Device agent exited with code 1',
    )

    mocks.supervisor.onExit.mockReturnValue({ kind: 'intentional' })
    second.emit('exit', 1)
    expect(createdChildren).toHaveLength(2)
  })

  it('restarts after an unexpected exit and retries after a crash-loop cooldown', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.supervisor.onExit.mockReturnValueOnce({ kind: 'restart' })
    runtime.startAgentProcess()
    createdChildren[0].emit('exit', 1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'agent',
      'Device agent exited unexpectedly; restarting',
    )
    expect(createdChildren).toHaveLength(2)

    mocks.supervisor.onExit.mockReturnValueOnce({ kind: 'crash-loop-limit' })
    createdChildren[1].emit('exit', 1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'agent',
      'Device agent crash loop detected; retrying after cooldown',
    )
    vi.advanceTimersByTime(10 * 60 * 1000)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Crash-loop cooldown elapsed; retrying agent',
    )
    expect(createdChildren).toHaveLength(3)
  })

  it('skips crash-loop retry when an agent is already running', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.supervisor.onExit.mockReturnValueOnce({ kind: 'crash-loop-limit' })
    runtime.startAgentProcess()
    createdChildren[0].emit('exit', 1)
    runtime.startAgentProcess()
    const started = createdChildren.length
    vi.advanceTimersByTime(10 * 60 * 1000)
    expect(createdChildren).toHaveLength(started)
  })

  it('cleans up files and notifies hooks when the agent reports remote unpair', () => {
    const notifyDeviceUnpaired = vi.fn()
    runtime.configureAgentRuntime({ notifyDeviceUnpaired })
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) =>
        candidate === mocks.paths.AGENT_DIR ||
        candidate === mocks.paths.EMULATOR_DIR ||
        candidate === mocks.paths.AGENT_CONFIG_FILE,
    )
    mocks.fs.readdirSync.mockReturnValue(['keep.json', 'skip.txt', 'busy.json'])
    mocks.fs.unlinkSync.mockImplementation((file: string) => {
      if (file.endsWith('busy.json')) throw new Error('busy')
    })
    runtime.startAgentProcess()
    const child = createdChildren[0]
    child.emitStdout('__HOMEPOT_UNPAIRED__')
    expect(mocks.supervisor.markIntentionalStop).toHaveBeenCalled()
    child.emit('exit', 43)

    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Device agent stopped (unpaired)',
    )
    expect(mocks.fs.rmSync).toHaveBeenCalledWith(mocks.paths.AGENT_DIR, {
      recursive: true,
      force: true,
    })
    expect(mocks.fs.unlinkSync).toHaveBeenCalledWith(
      path.join(mocks.paths.EMULATOR_DIR, 'keep.json'),
    )
    expect(mocks.fs.unlinkSync).toHaveBeenCalledWith(
      path.join(mocks.paths.EMULATOR_DIR, 'busy.json'),
    )
    expect(notifyDeviceUnpaired).toHaveBeenCalledTimes(1)
    expect(runtime.isAgentChildRunning()).toBe(false)
  })

  it('handles remote-unpair cleanup failures and missing directories', () => {
    const notifyDeviceUnpaired = vi.fn()
    runtime.configureAgentRuntime({ notifyDeviceUnpaired })
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(false)
    runtime.startAgentProcess()
    createdChildren[0].emit('exit', 43)
    expect(notifyDeviceUnpaired).toHaveBeenCalledTimes(1)

    runtime.configureAgentRuntime({ notifyDeviceUnpaired: vi.fn() })
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) =>
        candidate === mocks.paths.AGENT_DIR || candidate === mocks.paths.EMULATOR_DIR,
    )
    mocks.fs.rmSync.mockImplementationOnce(() => {
      throw new Error('rm failed')
    })
    mocks.fs.readdirSync.mockImplementationOnce(() => {
      throw new Error('readdir failed')
    })
    runtime.startAgentProcess()
    createdChildren[1].emit('exit', 43)
    expect(notifyDeviceUnpaired).toHaveBeenCalledTimes(1)
  })

  it('kills the agent gracefully and escalates to SIGKILL after the grace period', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(true)
    runtime.startAgentProcess()
    const child = createdChildren[0]
    mocks.recordAppEvent.mockClear()

    runtime.killAgent()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith('info', 'agent', 'Stopping device agent')
    expect(mocks.writeCleanShutdownMarker).toHaveBeenCalledTimes(1)
    expect(child.kill).toHaveBeenCalledWith('SIGTERM')
    expect(runtime.isAgentChildRunning()).toBe(false)

    vi.advanceTimersByTime(35000)
    expect(child.kill).toHaveBeenCalledWith('SIGKILL')

    runtime.killAgent()
    expect(mocks.recordAppEvent).toHaveBeenCalledTimes(1)
  })

  it('reports shutdown marker and kill failures without throwing', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.writeCleanShutdownMarker.mockImplementation(() => {
      throw new Error('disk full')
    })
    runtime.startAgentProcess()
    runtime.killAgent()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Could not write agent clean-shutdown marker (/marker/clean-shutdown.marker): Error: disk full',
    )

    mocks.writeCleanShutdownMarker.mockReturnValue(undefined)
    const throwingChild = createChild({ killThrows: true })
    mocks.spawn.mockReturnValueOnce(throwingChild)
    runtime.startAgentProcess()
    expect(() => runtime.killAgent()).not.toThrow()
    expect(runtime.isAgentChildRunning()).toBe(false)
  })

  it('starts the device agent only when real credentials exist and handles service mode', async () => {
    await runtime.startDeviceAgentIfProvisioned()
    expect(mocks.agentServiceRunning).not.toHaveBeenCalled()

    setCreds({ device_id: 'dev-1', api_key: 'key-1', enrollment_method: 'emulated' })
    await runtime.startDeviceAgentIfProvisioned()
    expect(mocks.agentServiceRunning).not.toHaveBeenCalled()

    setCreds({ device_id: 'dev-1', api_key: 'key-1' })
    mocks.agentServiceRunning.mockReturnValue(false)
    mocks.recordAppEvent.mockClear()
    await runtime.startDeviceAgentIfProvisioned()
    expect(mocks.ensureAgentService).toHaveBeenCalledTimes(1)
    expect(mocks.supervisor.resetCrashLoop).toHaveBeenCalled()
    expect(mocks.spawn).toHaveBeenCalledTimes(1)

    mocks.spawn.mockClear()
    mocks.startServiceCommandExecutor.mockClear()
    mocks.agentServiceRunning.mockReset().mockReturnValueOnce(false).mockReturnValueOnce(true)
    await runtime.startDeviceAgentIfProvisioned()
    expect(mocks.ensureAgentService).toHaveBeenCalledTimes(2)
    expect(mocks.startServiceCommandExecutor).toHaveBeenCalledTimes(1)
    expect(mocks.spawn).not.toHaveBeenCalled()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'HomepotAgent service is running; using the service-owned agent over IPC',
    )

    mocks.readCredentialsFile
      .mockReset()
      .mockReturnValueOnce({ device_id: 'dev-1', api_key: 'key-1' })
      .mockReturnValueOnce({})
    mocks.agentServiceRunning.mockReset().mockReturnValueOnce(false).mockReturnValueOnce(true)
    await runtime.startDeviceAgentIfProvisioned()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'HomepotAgent service is running but the agent config could not be written',
    )
  })

  it('starts the hang watcher and kills a silent agent', () => {
    runtime.startAgentHangWatcher()
    vi.advanceTimersByTime(10000)
    expect(mocks.recordAppEvent).not.toHaveBeenCalled()

    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(true)
    runtime.startAgentProcess()
    const child = createdChildren[0]
    child.emitStdout('__HOMEPOT_AGENT_ALIVE__')
    vi.advanceTimersByTime(10000)
    expect(child.kill).not.toHaveBeenCalledWith('SIGKILL')

    child.kill.mockImplementationOnce(() => {
      throw new Error('already gone')
    })
    vi.advanceTimersByTime(60000)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'agent',
      'Device agent appears hung (no heartbeat); force-restarting',
    )
  })

  it('wakes the agent with SIGUSR1 and ignores unsupported/service modes', () => {
    const originalPlatform = process.platform
    try {
      Object.defineProperty(process, 'platform', { value: 'darwin', configurable: true })
      setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
      mocks.fs.existsSync.mockReturnValue(true)
      runtime.startAgentProcess()
      const child = createdChildren[0]
      mocks.recordAppEvent.mockClear()

      expect(runtime.wakeAgent('system-resume')).toBe(true)
      expect(child.kill).toHaveBeenCalledWith('SIGUSR1')
      expect(mocks.recordAppEvent).toHaveBeenCalledWith(
        'info',
        'agent',
        'Device agent wake signal sent after system-resume',
      )

      mocks.agentServiceRunning.mockReturnValue(true)
      expect(runtime.wakeAgent('network-change')).toBe(false)
      mocks.wakeServiceAgent.mockReturnValueOnce(true)
      expect(runtime.wakeAgent('network-change')).toBe(true)
      expect(mocks.wakeServiceAgent).toHaveBeenCalled()

      mocks.agentServiceRunning.mockReturnValue(false)
      Object.defineProperty(process, 'platform', { value: 'win32', configurable: true })
      expect(runtime.wakeAgent('network-change')).toBe(false)
      expect(child.kill).toHaveBeenCalledTimes(1)
    } finally {
      Object.defineProperty(process, 'platform', { value: originalPlatform, configurable: true })
    }
  })

  it('pauses the hang watchdog during sleep and wakes the agent on resume', () => {
    setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
    mocks.fs.existsSync.mockReturnValue(true)
    runtime.startAgentHangWatcher()
    runtime.startAgentProcess()
    const child = createdChildren[0]
    mocks.recordAppEvent.mockClear()
    child.kill.mockClear()

    runtime.handleSystemSuspend()
    vi.advanceTimersByTime(120000)
    expect(child.kill).not.toHaveBeenCalledWith('SIGKILL')

    runtime.handleSystemResume()
    expect(child.kill).toHaveBeenCalledWith('SIGUSR1')
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'System suspend detected; pausing agent hang watchdog',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'System resumed; checking device agent',
    )
  })

  it('starts a provisioned agent on resume when none is running', () => {
    const originalPlatform = process.platform
    try {
      Object.defineProperty(process, 'platform', { value: 'darwin', configurable: true })
      setCreds({ device_id: 'dev-1', api_key: 'key-1', device_name: 'POS' })
      mocks.fs.existsSync.mockReturnValue(true)
      runtime.handleSystemResume()
      expect(mocks.spawn).toHaveBeenCalledTimes(1)
    } finally {
      Object.defineProperty(process, 'platform', { value: originalPlatform, configurable: true })
    }
  })
})
