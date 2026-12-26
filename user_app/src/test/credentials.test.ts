import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import path from 'node:path'

const mocks = vi.hoisted(() => ({
  home: '/home/tester',
  hostname: vi.fn(() => 'test-host'),
  fs: {
    existsSync: vi.fn(),
    mkdirSync: vi.fn(),
    readFileSync: vi.fn(),
    writeFileSync: vi.fn(),
    chmodSync: vi.fn(),
  },
}))

vi.mock('node:os', () => ({
  default: {
    homedir: () => mocks.home,
    hostname: () => mocks.hostname(),
  },
}))

vi.mock('node:fs', () => ({
  default: mocks.fs,
}))

import {
  AGENT_CONFIG_FILE,
  AGENT_DIR,
  AGENT_IPC_TOKEN_FILE,
  CREDENTIALS_DIR,
  CREDENTIALS_FILE,
  EMULATOR_DIR,
  ensureCredentialsDir,
  getOrCreateDeviceIdentity,
  readCredentialsFile,
  resolveBackendUrl,
  writeCredentialsFile,
} from '../../electron/credentials'

beforeEach(() => {
  mocks.fs.existsSync.mockReset()
  mocks.fs.mkdirSync.mockReset()
  mocks.fs.readFileSync.mockReset()
  mocks.fs.writeFileSync.mockReset()
  mocks.fs.chmodSync.mockReset()
  mocks.hostname.mockReturnValue('test-host')
  vi.stubGlobal('crypto', { randomUUID: vi.fn(() => 'uuid-123') })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

describe('credentials', () => {
  it('derives the expected credential and agent paths', () => {
    expect(CREDENTIALS_DIR).toBe(path.join('/home/tester', '.homepot'))
    expect(CREDENTIALS_FILE).toBe(path.join('/home/tester', '.homepot', 'credentials'))
    expect(EMULATOR_DIR).toBe(path.join('/home/tester', '.homepot', 'emulators'))
    expect(AGENT_DIR).toBe(path.join(CREDENTIALS_DIR, 'agent'))
    expect(AGENT_CONFIG_FILE).toBe(path.join(AGENT_DIR, 'agent-config.json'))
    expect(AGENT_IPC_TOKEN_FILE).toBe(path.join(AGENT_DIR, 'ipc-token'))
  })

  it('creates the credentials directory only when missing', () => {
    mocks.fs.existsSync.mockReturnValue(false)
    ensureCredentialsDir()
    expect(mocks.fs.mkdirSync).toHaveBeenCalledWith(CREDENTIALS_DIR, {
      recursive: true,
      mode: 0o700,
    })

    mocks.fs.mkdirSync.mockClear()
    mocks.fs.existsSync.mockReturnValue(true)
    ensureCredentialsDir()
    expect(mocks.fs.mkdirSync).not.toHaveBeenCalled()
  })

  it('reads and writes credentials with graceful handling of invalid files', () => {
    mocks.fs.existsSync.mockReturnValue(false)
    expect(readCredentialsFile()).toEqual({})

    mocks.fs.existsSync.mockReturnValue(true)
    mocks.fs.readFileSync.mockReturnValue(JSON.stringify({ device_id: 'dev-1' }))
    expect(readCredentialsFile()).toEqual({ device_id: 'dev-1' })

    mocks.fs.readFileSync.mockImplementationOnce(() => {
      throw new Error('bad json')
    })
    expect(readCredentialsFile()).toEqual({})

    writeCredentialsFile({ device_id: 'dev-2', api_key: 'key-2' })
    expect(mocks.fs.writeFileSync).toHaveBeenCalledWith(
      CREDENTIALS_FILE,
      JSON.stringify({ device_id: 'dev-2', api_key: 'key-2' }, null, 2),
      { mode: 0o600 },
    )
    expect(mocks.fs.chmodSync).toHaveBeenCalledWith(CREDENTIALS_FILE, 0o600)
  })

  it('returns an existing identity or creates a new one', () => {
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.fs.readFileSync.mockReturnValue(
      JSON.stringify({ deviceId: 'device-existing', machineId: 'machine-1' }),
    )
    expect(getOrCreateDeviceIdentity()).toEqual({
      deviceId: 'device-existing',
      machineId: 'machine-1',
    })

    mocks.fs.readFileSync.mockImplementationOnce(() => {
      throw new Error('corrupt')
    })
    expect(getOrCreateDeviceIdentity()).toEqual({
      deviceId: 'device-uuid-123',
      machineId: 'test-host',
    })
    expect(mocks.fs.writeFileSync).toHaveBeenCalledWith(
      path.join(CREDENTIALS_DIR, 'identity'),
      JSON.stringify({ deviceId: 'device-uuid-123', machineId: 'test-host' }, null, 2),
      { mode: 0o600 },
    )
  })

  it('resolves the backend URL from env, credentials, or the local default', () => {
    expect(resolveBackendUrl({ backend_url: 'https://stored.example' })).toBe(
      'https://stored.example',
    )
    expect(resolveBackendUrl({})).toBe('http://localhost:8000')

    vi.stubEnv('HOMEPOT_BACKEND_URL', 'https://env.example')
    expect(resolveBackendUrl({ backend_url: 'https://stored.example' })).toBe('https://env.example')
  })
})
