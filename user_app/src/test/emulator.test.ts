import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import path from 'node:path'

const mocks = vi.hoisted(() => ({
  fs: {
    existsSync: vi.fn(),
    mkdirSync: vi.fn(),
    writeFileSync: vi.fn(),
    readFileSync: vi.fn(),
    readdirSync: vi.fn(),
    statSync: vi.fn(),
    unlinkSync: vi.fn(),
  },
  spawn: vi.fn(),
  recordAppEvent: vi.fn(),
  safeError: vi.fn(),
  safeLog: vi.fn(),
  findPython: vi.fn(),
  getProjectRoot: vi.fn(),
  packagedBinary: vi.fn(),
  ensureCredentialsDir: vi.fn(),
  readCredentialsFile: vi.fn(),
  writeCredentialsFile: vi.fn(),
  appendDeviceLog: vi.fn(),
  deviceLogFile: vi.fn(),
  removeDeviceLogs: vi.fn(),
  emulatorDir: '/home/tester/.homepot/emulators',
}))

vi.mock('node:fs', () => ({ default: mocks.fs }))

vi.mock('node:child_process', () => ({
  default: { spawn: (...args: unknown[]) => mocks.spawn(...args) },
  spawn: (...args: unknown[]) => mocks.spawn(...args),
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

vi.mock('../../electron/credentials', () => ({
  get EMULATOR_DIR() {
    return mocks.emulatorDir
  },
  ensureCredentialsDir: (...args: unknown[]) => mocks.ensureCredentialsDir(...args),
  readCredentialsFile: (...args: unknown[]) => mocks.readCredentialsFile(...args),
  writeCredentialsFile: (...args: unknown[]) => mocks.writeCredentialsFile(...args),
}))

vi.mock('../../electron/deviceLogs', () => ({
  appendDeviceLog: (...args: unknown[]) => mocks.appendDeviceLog(...args),
  deviceLogFile: (...args: unknown[]) => mocks.deviceLogFile(...args),
  removeDeviceLogs: (...args: unknown[]) => mocks.removeDeviceLogs(...args),
}))

interface FakeChild {
  pid: number
  killed: boolean
  kill: ReturnType<typeof vi.fn>
  stdoutHandlers: Record<string, (data: Buffer) => void>
  stderrHandlers: Record<string, (data: Buffer) => void>
  handlers: Record<string, (...args: unknown[]) => void>
  emitStdout: (text: string) => void
  emitStderr: (text: string) => void
  emit: (event: string, ...args: unknown[]) => void
}

interface EmulatorModule {
  adoptExistingEmulatorDevice: () => void
  killEmulator: () => void
  startEmulator: (config: {
    emulatorType: string
    backendUrl: string
    siteId: string
    bootstrapKey: string
    deviceName: string
    mockMac?: string
    mockIp?: string
    mockHostname?: string
  }) => Promise<{ deviceId: string; apiKey: string }>
  stopEmulator: () => boolean
  cleanupEmulator: () => number
  getEmulatorStatus: () => { running: boolean; pid: number | null; deviceId: string | null }
  resumePersistedEmulator: () => void
}

let children: FakeChild[] = []
let nextPid = 200

function createChild(options: { killed?: boolean; killThrows?: boolean } = {}): FakeChild {
  const stdoutHandlers: Record<string, (data: Buffer) => void> = {}
  const stderrHandlers: Record<string, (data: Buffer) => void> = {}
  const handlers: Record<string, (...args: unknown[]) => void> = {}
  const child: FakeChild = {
    pid: nextPid++,
    killed: options.killed ?? false,
    kill: vi.fn(() => {
      if (options.killThrows) throw new Error('kill failed')
    }),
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
  children.push(child)
  return child
}

const CONFIG = {
  emulatorType: 'linux_pos',
  backendUrl: 'http://localhost:8000',
  siteId: 'site-1',
  bootstrapKey: 'bootstrap-key',
  deviceName: 'POS-1',
}

let emulator: EmulatorModule

beforeEach(async () => {
  vi.useFakeTimers()
  vi.resetAllMocks()
  children = []
  nextPid = 200
  mocks.fs.readdirSync.mockReturnValue([])
  mocks.fs.statSync.mockReturnValue({ isDirectory: () => false, mtimeMs: 1 })
  mocks.findPython.mockReturnValue('/usr/bin/python3')
  mocks.getProjectRoot.mockReturnValue('/repo')
  mocks.packagedBinary.mockReturnValue(null)
  mocks.readCredentialsFile.mockReturnValue({})
  mocks.deviceLogFile.mockReturnValue('/logs/emulator-POS-1.log')
  mocks.removeDeviceLogs.mockReturnValue(0)
  mocks.spawn.mockImplementation(() => createChild())
  vi.resetModules()
  emulator = (await import('../../electron/emulator')) as EmulatorModule
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('emulator adoption and persistence', () => {
  it('skips adoption when credentials already exist or there is no emulator file', () => {
    mocks.readCredentialsFile.mockReturnValue({ device_id: 'dev-1' })
    emulator.adoptExistingEmulatorDevice()
    expect(mocks.ensureCredentialsDir).not.toHaveBeenCalled()

    mocks.readCredentialsFile.mockReturnValue({})
    mocks.fs.existsSync.mockReturnValue(false)
    emulator.adoptExistingEmulatorDevice()
    expect(mocks.writeCredentialsFile).not.toHaveBeenCalled()
  })

  it('adopts the newest valid emulator credential file and maps optional fields', () => {
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.fs.readdirSync.mockReturnValue([
      'ignore.txt',
      'old.json',
      'old-config.json',
      'directory.json',
      'new.json',
    ])
    const oldFile = path.join(mocks.emulatorDir, 'old.json')
    const directoryFile = path.join(mocks.emulatorDir, 'directory.json')
    const newFile = path.join(mocks.emulatorDir, 'new.json')
    mocks.fs.statSync.mockImplementation((file: string) => {
      if (file === directoryFile) return { isDirectory: () => true, mtimeMs: 300 }
      if (file === oldFile) return { isDirectory: () => false, mtimeMs: 100 }
      return { isDirectory: () => false, mtimeMs: 200 }
    })
    mocks.fs.readFileSync.mockReturnValue(
      JSON.stringify({
        device_id: 'emu-1',
        api_key: 'emu-key',
        device_name: 'Emulated POS',
        device_type: 'phone',
        os_details: 'Android 14',
        site_id: 'site-1',
      }),
    )

    emulator.adoptExistingEmulatorDevice()

    expect(mocks.fs.readFileSync).toHaveBeenCalledWith(newFile, 'utf-8')
    expect(mocks.writeCredentialsFile).toHaveBeenCalledWith({
      device_id: 'emu-1',
      api_key: 'emu-key',
      device_name: 'Emulated POS',
      device_type: 'phone',
      device_os: 'Android 14',
      site_id: 'site-1',
      enrollment_method: 'emulated',
    })
    expect(mocks.safeLog).toHaveBeenCalledWith('[emulator] Adopted persisted device Emulated POS')
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'setup',
      'Adopted existing emulated device (Emulated POS)',
    )
  })

  it('ignores incomplete emulator credentials and reports read failures', () => {
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.fs.readdirSync.mockReturnValue(['file.json'])
    mocks.fs.readFileSync.mockReturnValueOnce(JSON.stringify({ device_id: 'only-id' }))
    emulator.adoptExistingEmulatorDevice()
    expect(mocks.writeCredentialsFile).not.toHaveBeenCalled()

    mocks.fs.readFileSync.mockReturnValueOnce(
      JSON.stringify({ device_id: 'emu-2', api_key: 'key-2' }),
    )
    emulator.adoptExistingEmulatorDevice()
    expect(mocks.writeCredentialsFile).toHaveBeenCalledWith(
      expect.objectContaining({
        device_type: 'pos_terminal',
        device_name: '',
        device_os: '',
        site_id: '',
      }),
    )
    expect(mocks.safeLog).toHaveBeenCalledWith('[emulator] Adopted persisted device emu-2')

    mocks.fs.readFileSync.mockImplementationOnce(() => {
      throw new Error('bad json')
    })
    emulator.adoptExistingEmulatorDevice()
    expect(mocks.safeError).toHaveBeenCalledWith(
      '[emulator] Failed to adopt persisted device: Error: bad json',
    )
  })
})

describe('emulator lifecycle', () => {
  it('starts an emulator, handles process output/events, and reports status', async () => {
    const configPath = path.join(mocks.emulatorDir, 'POS-1-config.json')
    const credsPath = path.join(mocks.emulatorDir, 'POS-1.json')
    let credsReady = false
    mocks.fs.existsSync.mockImplementation((file: string) => {
      if (file === mocks.emulatorDir) return false
      if (file === credsPath) return credsReady
      return file.endsWith('_emulator.py')
    })
    mocks.fs.readFileSync.mockReturnValue(
      JSON.stringify({ device_id: 'emu-device', api_key: 'emu-key' }),
    )

    const promise = emulator.startEmulator(CONFIG)
    expect(mocks.fs.mkdirSync).toHaveBeenCalledWith(mocks.emulatorDir, {
      recursive: true,
      mode: 0o700,
    })
    expect(mocks.fs.writeFileSync).toHaveBeenCalledWith(
      configPath,
      expect.stringContaining('linux_pos'),
      { mode: 0o600 },
    )
    expect(mocks.spawn).toHaveBeenCalledWith(
      '/usr/bin/python3',
      ['-u', path.join('/repo', 'emulators', 'linux_pos_emulator.py'), '--config', configPath],
      expect.objectContaining({ cwd: '/repo', stdio: ['ignore', 'pipe', 'pipe'] }),
    )
    expect(emulator.getEmulatorStatus()).toEqual({
      running: true,
      pid: 200,
      deviceId: null,
    })

    const child = children[0]
    child.emitStdout('line one\nline two\n\n')
    child.emitStderr('warning\n\n')
    child.emit('error', new Error('spawn failed'))
    expect(mocks.safeLog).toHaveBeenCalledWith('[emulator] line one')
    expect(mocks.appendDeviceLog).toHaveBeenCalledWith(
      '/logs/emulator-POS-1.log',
      'emulator',
      'line one',
    )
    expect(mocks.safeError).toHaveBeenCalledWith('[emulator:err] warning')
    expect(mocks.appendDeviceLog).toHaveBeenCalledWith(
      '/logs/emulator-POS-1.log',
      'emulator:err',
      'warning',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'emulator',
      'Device emulator process error: spawn failed',
    )

    credsReady = true
    await vi.advanceTimersByTimeAsync(500)
    await expect(promise).resolves.toEqual({ deviceId: 'emu-device', apiKey: 'emu-key' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'emulator',
      'Device emulator started successfully',
    )
    expect(emulator.getEmulatorStatus().deviceId).toBe('emu-device')

    child.emit('exit', 0)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'emulator',
      'Device emulator exited with code 0',
    )
    expect(emulator.getEmulatorStatus()).toEqual({ running: false, pid: null, deviceId: null })
  })

  it('uses a packaged binary and tolerates invalid credential polling', async () => {
    mocks.packagedBinary.mockReturnValue('/bin/homepot-emulator')
    const credsPath = path.join(mocks.emulatorDir, 'POS-1.json')
    let credsReady = true
    mocks.fs.existsSync.mockImplementation((file: string) => {
      if (file === credsPath) return credsReady
      return true
    })
    mocks.fs.readFileSync
      .mockImplementationOnce(() => {
        throw new Error('still writing')
      })
      .mockReturnValueOnce(JSON.stringify({ device_id: 'incomplete' }))
      .mockReturnValueOnce(JSON.stringify({ device_id: 'emu-packaged', api_key: 'packaged-key' }))

    const promise = emulator.startEmulator(CONFIG)
    expect(mocks.fs.unlinkSync).toHaveBeenCalledWith(credsPath)
    expect(mocks.spawn).toHaveBeenCalledWith(
      '/bin/homepot-emulator',
      ['--config', path.join(mocks.emulatorDir, 'POS-1-config.json')],
      expect.objectContaining({ cwd: undefined }),
    )

    credsReady = true
    await vi.advanceTimersByTimeAsync(500)
    await vi.advanceTimersByTimeAsync(500)
    await expect(promise).resolves.toEqual({
      deviceId: 'emu-packaged',
      apiKey: 'packaged-key',
    })
  })

  it('reports missing emulator scripts and process start failures', async () => {
    mocks.fs.existsSync.mockReturnValue(false)
    await expect(emulator.startEmulator(CONFIG)).rejects.toThrow('Emulator script not found')
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'emulator',
      expect.stringContaining('Device emulator failed to start: Emulator script not found'),
    )
  })

  it('surfaces stderr output when the emulator exits before provisioning', async () => {
    const credsPath = path.join(mocks.emulatorDir, 'POS-1.json')
    mocks.fs.existsSync.mockImplementation((file: string) => {
      if (file === mocks.emulatorDir) return true
      if (file === credsPath) return false
      if (file.endsWith('_emulator.py')) return true
      return false
    })

    const promise = emulator.startEmulator(CONFIG)
    const assertion = expect(promise).rejects.toThrow(
      'Device emulator failed to start. Emulator output: missing module httpx',
    )
    const child = children[0]
    child.emitStderr('missing module httpx')
    child.emit('exit', 1)
    await vi.advanceTimersByTimeAsync(500)
    await assertion
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'setup',
      'Device emulator setup timed out',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'emulator',
      'Device emulator exited with code 1',
    )
  })

  it('times out when the emulator never provisions credentials', async () => {
    const credsPath = path.join(mocks.emulatorDir, 'POS-1.json')
    mocks.fs.existsSync.mockImplementation((file: string) => {
      if (file === credsPath) return false
      return file.endsWith('_emulator.py')
    })

    const promise = emulator.startEmulator(CONFIG)
    const assertion = expect(promise).rejects.toThrow(
      'The emulator did not provision within 30 seconds.',
    )
    await vi.advanceTimersByTimeAsync(30000)
    await assertion
  })

  it('stops and cleans up emulator state, with SIGKILL escalation and failure handling', async () => {
    mocks.fs.existsSync.mockImplementation((file: string) => {
      if (file === mocks.emulatorDir) return true
      return false
    })
    mocks.fs.readdirSync.mockReturnValue(['one.json', 'skip.txt', 'busy.json'])
    mocks.fs.unlinkSync
      .mockImplementationOnce(() => undefined)
      .mockImplementationOnce(() => {
        throw new Error('busy')
      })
    mocks.removeDeviceLogs.mockReturnValue(1)
    expect(emulator.cleanupEmulator()).toBe(2)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'emulator',
      'Cleaned up 2 emulator stash file(s) after unpair',
    )

    mocks.fs.existsSync.mockReturnValue(false)
    mocks.removeDeviceLogs.mockReturnValue(0)
    expect(emulator.cleanupEmulator()).toBe(0)

    const credsPath = path.join(mocks.emulatorDir, 'POS-1.json')
    let credsReady = false
    mocks.fs.existsSync.mockImplementation((file: string) => {
      if (file === credsPath) return credsReady
      return true
    })
    mocks.fs.readFileSync.mockReturnValue(JSON.stringify({ device_id: 'emu-kill', api_key: 'key' }))
    const startPromise = emulator.startEmulator(CONFIG)
    credsReady = true
    await vi.advanceTimersByTimeAsync(500)
    await startPromise
    const child = children.filter((item) => item.pid === 200)[0]
    mocks.recordAppEvent.mockClear()

    expect(emulator.stopEmulator()).toBe(true)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'emulator',
      'Stopping device emulator',
    )
    expect(child.kill).toHaveBeenCalledWith('SIGTERM')
    await vi.advanceTimersByTimeAsync(3000)
    expect(child.kill).toHaveBeenCalledWith('SIGKILL')

    emulator.killEmulator()
    expect(mocks.recordAppEvent).toHaveBeenCalledTimes(1)

    const throwingChild = createChild({ killThrows: true })
    mocks.spawn.mockReturnValueOnce(throwingChild)
    const secondPromise = emulator.startEmulator(CONFIG)
    await vi.advanceTimersByTimeAsync(500)
    await secondPromise
    expect(() => emulator.killEmulator()).not.toThrow()
    expect(emulator.getEmulatorStatus().running).toBe(false)
  })
})

describe('emulator resume', () => {
  it('requires an emulator-credentialed device and existing files', () => {
    mocks.readCredentialsFile.mockReturnValue({ enrollment_method: 'emulated', device_id: 'dev-1' })
    emulator.resumePersistedEmulator()
    expect(mocks.recordAppEvent).not.toHaveBeenCalled()

    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    mocks.readCredentialsFile.mockReturnValue({
      enrollment_method: 'emulated',
      device_id: 'dev-1',
      device_name: 'POS-1',
    })
    mocks.fs.existsSync.mockReturnValue(false)
    emulator.resumePersistedEmulator()
    expect(warnSpy).toHaveBeenCalledWith(
      '[emulator] Cannot resume POS-1: saved config or credentials are missing',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'emulator',
      'Saved device emulator could not resume because local files are missing',
    )
  })

  it('resumes a saved emulator and reports failures', () => {
    mocks.readCredentialsFile.mockReturnValue({
      enrollment_method: 'emulated',
      device_id: 'dev-1',
      device_name: 'POS-1',
    })
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.fs.readFileSync.mockReturnValueOnce(JSON.stringify({ os_details: 'Windows 11' }))

    emulator.resumePersistedEmulator()
    expect(mocks.spawn).toHaveBeenCalledWith(
      '/usr/bin/python3',
      [
        '-u',
        path.join('/repo', 'emulators', 'windows_pos_emulator.py'),
        '--config',
        path.join(mocks.emulatorDir, 'POS-1-config.json'),
      ],
      expect.objectContaining({ cwd: '/repo' }),
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'emulator',
      'Saved device emulator resumed successfully',
    )
    expect(emulator.getEmulatorStatus()).toEqual({
      running: true,
      pid: 200,
      deviceId: 'dev-1',
    })

    mocks.fs.readFileSync.mockImplementationOnce(() => {
      throw new Error('bad config')
    })
    emulator.resumePersistedEmulator()
    expect(mocks.safeError).toHaveBeenCalledWith(
      '[emulator] Failed to resume POS-1: Error: bad config',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'emulator',
      'Saved device emulator failed to resume: bad config',
    )
  })

  it('supports emulator type inference and explicit emulator configs', () => {
    mocks.readCredentialsFile.mockReturnValue({
      enrollment_method: 'emulated',
      device_id: 'dev-1',
      device_name: 'POS-1',
    })
    mocks.fs.existsSync.mockReturnValue(true)
    for (const [config, script] of [
      [{ os_details: 'Android 14' }, 'android_pos_emulator.py'],
      [{ os_details: 'macOS 14' }, 'macos_pos_emulator.py'],
      [{ os_details: 'iOS 17' }, 'ios_pos_emulator.py'],
      [{ emulator_type: 'linux_pos' }, 'linux_pos_emulator.py'],
      [{ os_details: 'unknown' }, 'linux_pos_emulator.py'],
    ] as const) {
      mocks.spawn.mockClear()
      mocks.fs.readFileSync.mockReturnValueOnce(JSON.stringify(config))
      emulator.resumePersistedEmulator()
      expect(mocks.spawn.mock.calls.at(-1)?.[1]).toContain(path.join('/repo', 'emulators', script))
    }
  })
})
