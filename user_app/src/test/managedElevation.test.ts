import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const mocks = vi.hoisted(() => ({
  recordAppEvent: vi.fn(),
  getProjectRoot: vi.fn(),
  execFileImpl: vi.fn(),
  execFileSyncImpl: vi.fn(),
}))

vi.mock('../../electron/appLog', () => ({
  recordAppEvent: (...args: unknown[]) => mocks.recordAppEvent(...args),
}))

vi.mock('../../electron/appPaths', () => ({
  getProjectRoot: () => mocks.getProjectRoot(),
}))

vi.mock('node:child_process', async () => {
  const util = await import('node:util')
  type ExecCallback = (error: unknown, stdout?: string, stderr?: string) => void
  const execFile = (...args: unknown[]) => {
    mocks.execFileImpl(...args)
  }
  Object.assign(execFile, {
    [util.promisify.custom]: (...args: unknown[]) =>
      new Promise((resolve, reject) => {
        const callback: ExecCallback = (error, stdout = '', stderr = '') => {
          if (error) reject(error)
          else resolve({ stdout, stderr })
        }
        mocks.execFileImpl(...args, callback)
      }),
  })
  const execFileSync = (...args: unknown[]) => mocks.execFileSyncImpl(...args)
  return {
    execFile,
    execFileSync,
    default: { execFile, execFileSync },
  }
})

import {
  deprovisionManagedElevation,
  elevationSupported,
  installManagedElevation,
  managedElevationStatus,
  repairStaleElevationOnStartup,
  runPosixElevationOp,
  runWindowsElevationOp,
} from '../../electron/managedElevation'

type ExecCallback = (error: unknown, stdout?: string, stderr?: string) => void
type ExecFileHandler = (
  command: string,
  args: string[],
  callback: ExecCallback,
) => void

const originalPlatform = process.platform
const originalElevationRoot = process.env.HOMEPOT_ELEVATION_ROOT
const originalCtlPath = process.env.HOMEPOT_CTL_PATH

let tempRoot = ''
let elevationRoot = ''
let privilegedDir = ''

function setPlatform(platform: NodeJS.Platform): void {
  Object.defineProperty(process, 'platform', { value: platform, configurable: true })
}

function setExecFile(handler: ExecFileHandler): void {
  mocks.execFileImpl.mockImplementation((...rawArgs: unknown[]) => {
    const callback = rawArgs[rawArgs.length - 1] as ExecCallback
    const command = rawArgs[0] as string
    const commandArgs = (rawArgs[1] as string[] | undefined) ?? []
    handler(command, commandArgs, callback)
  })
}

function writeFile(filePath: string, content = 'x'): void {
  fs.mkdirSync(path.dirname(filePath), { recursive: true })
  fs.writeFileSync(filePath, content)
}

function installedCtl(): string {
  return path.join(
    elevationRoot,
    process.platform === 'win32' ? 'homepot-ctl.ps1' : 'homepot-ctl',
  )
}

function dropinPath(): string {
  return process.platform === 'win32'
    ? path.join(elevationRoot, 'elevation_installed.marker')
    : path.join(elevationRoot, 'sudoers.d', 'homepot')
}

function installStatusPath(): string {
  return path.join(elevationRoot, 'elevation_install_status.txt')
}

function approvalMarkerPath(): string {
  return path.join(elevationRoot, 'elevation_installed.marker')
}

function createInstalledFiles(options: { ctl?: boolean; marker?: boolean } = {}): void {
  if (options.ctl !== false) writeFile(installedCtl(), '#!/bin/sh\n')
  if (options.marker !== false) writeFile(dropinPath(), 'installed')
}

function provisionedStatus(): string {
  return JSON.stringify({ installed: 'yes', provisioned: 'yes', allowlist: 'yes' })
}

function callsFor(prefix: string, args?: string[]): unknown[][] {
  return mocks.execFileImpl.mock.calls.filter((call) => {
    if (call[0] !== prefix) return false
    if (!args) return true
    const callArgs = (call[1] as string[] | undefined) ?? []
    return args.every((arg) => callArgs.includes(arg))
  })
}

beforeEach(() => {
  tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'homepot-elevation-'))
  privilegedDir = path.join(tempRoot, 'user_app', 'electron', 'privileged')
  elevationRoot = path.join(tempRoot, 'elevation-root')
  fs.mkdirSync(privilegedDir, { recursive: true })
  fs.mkdirSync(elevationRoot, { recursive: true })
  for (const name of [
    'homepot-ctl',
    'homepot-ctl-install.sh',
    'homepot-ctl.ps1',
    'homepot-ctl-install.ps1',
  ]) {
    writeFile(path.join(privilegedDir, name), 'helper')
  }

  process.env.HOMEPOT_ELEVATION_ROOT = elevationRoot
  delete process.env.HOMEPOT_CTL_PATH
  setPlatform(originalPlatform)
  mocks.getProjectRoot.mockReturnValue(tempRoot)
  mocks.recordAppEvent.mockReset()
  mocks.execFileImpl.mockReset()
  mocks.execFileSyncImpl.mockReset()

  setExecFile((command, args, callback) => {
    if (command === 'sudo' && args[2] === 'status') {
      callback(null, provisionedStatus(), '')
      return
    }
    callback(null, '', '')
  })
  mocks.execFileSyncImpl.mockImplementation((command: string, args: string[]) => {
    if (command === 'sudo' && args[2] === 'status') return provisionedStatus()
    return 'current'
  })
})

afterEach(() => {
  setPlatform(originalPlatform)
  if (originalElevationRoot === undefined) delete process.env.HOMEPOT_ELEVATION_ROOT
  else process.env.HOMEPOT_ELEVATION_ROOT = originalElevationRoot
  if (originalCtlPath === undefined) delete process.env.HOMEPOT_CTL_PATH
  else process.env.HOMEPOT_CTL_PATH = originalCtlPath
  fs.rmSync(tempRoot, { recursive: true, force: true })
})

describe('elevationSupport', () => {
  it('supports macOS, Linux, and Windows and rejects other platforms', () => {
    for (const platform of ['darwin', 'linux', 'win32'] as const) {
      setPlatform(platform)
      expect(elevationSupported()).toBe(true)
    }
    setPlatform('aix')
    expect(elevationSupported()).toBe(false)
  })
})

describe('managedElevationStatus', () => {
  it('uses the helper status probe on POSIX when installed', () => {
    setPlatform('linux')
    createInstalledFiles()

    const status = managedElevationStatus()

    expect(status).toEqual({
      supported: true,
      installed: true,
      provisioned: true,
      taskCurrent: true,
      ops: ['restart', 'shutdown'],
    })
    expect(mocks.execFileSyncImpl).toHaveBeenCalledWith(
      'sudo',
      ['-n', installedCtl(), 'status'],
      expect.any(Object),
    )
  })

  it('falls back to the visible marker when the POSIX status probe fails', () => {
    setPlatform('darwin')
    createInstalledFiles()
    mocks.execFileSyncImpl.mockImplementation(() => {
      throw new Error('sudo unavailable')
    })

    const status = managedElevationStatus()

    expect(status.installed).toBe(true)
    expect(status.provisioned).toBe(true)
  })

  it('reports not installed when the POSIX helper is absent', () => {
    setPlatform('linux')
    const status = managedElevationStatus()

    expect(status.installed).toBe(false)
    expect(status.provisioned).toBe(false)
    expect(callsFor('sudo')).toHaveLength(0)
  })

  it('reads Windows installation, marker, and task status', () => {
    setPlatform('win32')
    createInstalledFiles()

    mocks.execFileSyncImpl.mockReturnValue('current')
    expect(managedElevationStatus()).toMatchObject({
      supported: true,
      installed: true,
      provisioned: true,
      taskCurrent: true,
    })

    mocks.execFileSyncImpl.mockReturnValue('stale')
    expect(managedElevationStatus().taskCurrent).toBe(false)

    mocks.execFileSyncImpl.mockReturnValue('missing')
    expect(managedElevationStatus().taskCurrent).toBe(false)

    mocks.execFileSyncImpl.mockReturnValue('unexpected')
    expect(managedElevationStatus().taskCurrent).toBe(true)

    mocks.execFileSyncImpl.mockImplementation(() => {
      throw new Error('powershell unavailable')
    })
    expect(managedElevationStatus().taskCurrent).toBe(true)
  })

  it('reports unsupported platforms without probing', () => {
    setPlatform('aix')
    const status = managedElevationStatus()

    expect(status).toEqual({
      supported: false,
      installed: false,
      provisioned: false,
      taskCurrent: true,
      ops: ['restart', 'shutdown'],
    })
  })
})

describe('installManagedElevation', () => {
  it('rejects unsupported platforms and missing installer files', async () => {
    setPlatform('aix')
    expect(await installManagedElevation()).toEqual({
      installed: false,
      reason: 'Manage elevation is only available on macOS, Linux, and Windows',
    })

    setPlatform('linux')
    fs.rmSync(path.join(privilegedDir, 'homepot-ctl-install.sh'))
    expect(await installManagedElevation()).toEqual({
      installed: false,
      reason: `Elevation installer not found (${path.join(privilegedDir, 'homepot-ctl-install.sh')})`,
    })
    expect(mocks.execFileImpl).not.toHaveBeenCalled()
  })

  it('installs and verifies managed elevation on Linux', async () => {
    setPlatform('linux')
    setExecFile((command, args, callback) => {
      if (command === 'pkexec') {
        createInstalledFiles()
        callback(null, '', '')
        return
      }
      if (command === 'sudo' && args[2] === 'status') {
        callback(null, provisionedStatus(), '')
        return
      }
      callback(null, '', '')
    })

    const result = await installManagedElevation()

    expect(result).toEqual({ installed: true, reason: null })
    const pkexecCalls = callsFor('pkexec')
    expect(pkexecCalls).toHaveLength(1)
    const pkexecArgs = pkexecCalls[0][1] as string[]
    expect(pkexecArgs.slice(0, 4)).toEqual([
      '/bin/sh',
      path.join(privilegedDir, 'homepot-ctl-install.sh'),
      '--ctl',
      path.join(privilegedDir, 'homepot-ctl'),
    ])
    expect(pkexecArgs).toContain('--uid')
    expect(pkexecArgs).toEqual(expect.arrayContaining(['--root', elevationRoot]))
    expect(callsFor('sudo', ['ensure-allowlist'])).toHaveLength(1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'elevation',
      'Managed elevation installed',
    )
  })

  it('installs managed elevation through osascript on macOS', async () => {
    setPlatform('darwin')
    setExecFile((command, args, callback) => {
      if (command === 'osascript') {
        createInstalledFiles()
        callback(null, '', '')
        return
      }
      if (command === 'sudo' && args[2] === 'status') {
        callback(null, provisionedStatus(), '')
        return
      }
      callback(null, '', '')
    })

    const result = await installManagedElevation()

    expect(result).toEqual({ installed: true, reason: null })
    const osascriptCall = callsFor('osascript')[0]
    expect(osascriptCall).toBeTruthy()
    expect(osascriptCall[1]).toEqual([
      '-e',
      expect.stringContaining('with administrator privileges'),
    ])
    expect(fs.existsSync(approvalMarkerPath())).toBe(true)
  })

  it('remembers macOS approval and reuses it without prompting again', async () => {
    setPlatform('darwin')
    setExecFile((command, args, callback) => {
      if (command === 'osascript') {
        createInstalledFiles()
        callback(null, '', '')
        return
      }
      if (command === 'sudo' && args[2] === 'status') {
        callback(null, provisionedStatus(), '')
        return
      }
      callback(null, '', '')
    })

    expect(await installManagedElevation()).toEqual({ installed: true, reason: null })
    expect(callsFor('osascript')).toHaveLength(1)
    expect(fs.existsSync(approvalMarkerPath())).toBe(true)

    mocks.recordAppEvent.mockClear()
    expect(await installManagedElevation()).toEqual({ installed: true, reason: null })
    expect(callsFor('osascript')).toHaveLength(1)
    expect(callsFor('sudo', ['ensure-allowlist'])).toHaveLength(2)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'elevation',
      'Reusing previously approved managed elevation',
    )
  })

  it('adopts and remembers a pre-existing installed POSIX elevation', async () => {
    setPlatform('darwin')
    createInstalledFiles()
    expect(fs.existsSync(approvalMarkerPath())).toBe(false)

    expect(await installManagedElevation()).toEqual({ installed: true, reason: null })
    expect(callsFor('osascript')).toHaveLength(0)
    expect(callsFor('sudo', ['ensure-allowlist'])).toHaveLength(1)
    expect(fs.existsSync(approvalMarkerPath())).toBe(true)
  })

  it('runs the installer again when remembered approval cannot be reused', async () => {
    setPlatform('darwin')
    createInstalledFiles()
    writeFile(approvalMarkerPath(), 'installed')
    setExecFile((command, args, callback) => {
      if (command === 'osascript') {
        createInstalledFiles()
        callback(null, '', '')
        return
      }
      if (command === 'sudo' && args[2] === 'status') {
        callback(null, provisionedStatus(), '')
        return
      }
      if (command === 'sudo' && args[2] === 'ensure-allowlist') {
        callback(new Error('sudo rule missing'))
        return
      }
      callback(null, '', '')
    })

    expect(await installManagedElevation()).toEqual({ installed: true, reason: null })
    expect(callsFor('osascript')).toHaveLength(1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'elevation',
      expect.stringContaining('could not be reused'),
    )
  })

  it('warns when the helper installs but the allowlist cannot be staged', async () => {
    setPlatform('linux')
    setExecFile((command, args, callback) => {
      if (command === 'pkexec') {
        createInstalledFiles()
        callback(null, '', '')
        return
      }
      if (command === 'sudo' && args[2] === 'status') {
        callback(null, provisionedStatus(), '')
        return
      }
      if (command === 'sudo' && args[2] === 'ensure-allowlist') {
        callback(new Error('allowlist denied'))
        return
      }
      callback(null, '', '')
    })

    expect(await installManagedElevation()).toEqual({ installed: true, reason: null })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'elevation',
      expect.stringContaining('allowlist could not be staged'),
    )
  })

  it('returns the installer error when elevation installation fails', async () => {
    setPlatform('linux')
    setExecFile((_command, _args, callback) => {
      callback(new Error('cancelled by user'))
    })

    expect(await installManagedElevation()).toEqual({
      installed: false,
      reason: 'cancelled by user',
    })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'elevation',
      'Managed elevation install failed: cancelled by user',
    )
  })

  it('installs and verifies managed elevation on Windows', async () => {
    setPlatform('win32')
    const insertionOrder: string[] = []
    setExecFile((command, args, callback) => {
      if (command === 'powershell') {
        insertionOrder.push('powershell')
        const script = args.join(' ')
        expect(script).toContain('Start-Process')
        writeFile(dropinPath(), 'installed')
        callback(null, '', '')
        return
      }
      insertionOrder.push(command)
      callback(null, '', '')
    })

    const result = await installManagedElevation()

    expect(result).toEqual({ installed: true, reason: null })
    expect(insertionOrder).toEqual(['powershell'])
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'elevation',
      'Managed elevation installed',
    )
  })

  it('reports a Windows installer failure from the status file', async () => {
    setPlatform('win32')
    writeFile(installStatusPath(), 'installer failed')
    setExecFile((command, _args, callback) => {
      if (command === 'powershell') {
        createInstalledFiles()
      }
      callback(null, '', '')
    })

    const result = await installManagedElevation()

    expect(result).toEqual({ installed: false, reason: 'installer failed' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'elevation',
      'Managed elevation install failed: installer failed',
    )
  })

  it('reuses remembered Windows approval without another UAC prompt', async () => {
    setPlatform('win32')
    createInstalledFiles()
    writeFile(approvalMarkerPath(), 'installed')
    mocks.execFileSyncImpl.mockReturnValue('current')

    expect(await installManagedElevation()).toEqual({ installed: true, reason: null })
    expect(callsFor('powershell')).toHaveLength(0)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'elevation',
      'Reusing previously approved managed elevation',
    )
  })
})

describe('deprovisionManagedElevation', () => {
  it('succeeds without action on unsupported platforms and when the helper is missing', async () => {
    setPlatform('aix')
    expect(await deprovisionManagedElevation()).toEqual({
      deprovisioned: true,
      reason: null,
    })

    setPlatform('linux')
    expect(await deprovisionManagedElevation()).toEqual({
      deprovisioned: true,
      reason: null,
    })
    expect(mocks.execFileImpl).not.toHaveBeenCalled()
  })

  it('skips deprovisioning on POSIX when the rule is not provisioned', async () => {
    setPlatform('linux')
    createInstalledFiles({ marker: false })
    setExecFile((command, args, callback) => {
      if (command === 'sudo' && args[2] === 'status') {
        callback(null, JSON.stringify({ installed: 'yes', provisioned: 'no' }), '')
        return
      }
      callback(null, '', '')
    })

    expect(await deprovisionManagedElevation()).toEqual({
      deprovisioned: true,
      reason: null,
    })
    expect(callsFor('sudo', ['deprovision'])).toHaveLength(0)
  })

  it('deprovisions POSIX managed elevation through the helper', async () => {
    setPlatform('linux')
    createInstalledFiles()
    writeFile(approvalMarkerPath(), 'installed')

    const result = await deprovisionManagedElevation()

    expect(result).toEqual({ deprovisioned: true, reason: null })
    expect(callsFor('sudo', ['deprovision'])).toHaveLength(1)
    expect(fs.existsSync(approvalMarkerPath())).toBe(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'elevation',
      'Managed elevation deprovisioned',
    )
  })

  it('reports POSIX deprovision failures', async () => {
    setPlatform('linux')
    createInstalledFiles()
    setExecFile((command, args, callback) => {
      if (command === 'sudo' && args[2] === 'status') {
        callback(null, provisionedStatus(), '')
        return
      }
      if (command === 'sudo' && args[2] === 'deprovision') {
        callback(new Error('sudo failed'))
        return
      }
      callback(null, '', '')
    })

    expect(await deprovisionManagedElevation()).toEqual({
      deprovisioned: false,
      reason: 'sudo failed',
    })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'elevation',
      'Managed elevation deprovision failed: Error: sudo failed',
    )
  })

  it('skips or blocks Windows deprovisioning based on marker and helper presence', async () => {
    setPlatform('win32')
    expect(await deprovisionManagedElevation()).toEqual({
      deprovisioned: true,
      reason: null,
    })

    createInstalledFiles({ ctl: false })
    expect(await deprovisionManagedElevation()).toEqual({
      deprovisioned: false,
      reason: 'homepot-ctl is not installed on this device',
    })
    expect(mocks.execFileImpl).not.toHaveBeenCalled()
  })

  it('removes the scheduled task and marker on Windows', async () => {
    setPlatform('win32')
    createInstalledFiles()

    const result = await deprovisionManagedElevation()

    expect(result).toEqual({ deprovisioned: true, reason: null })
    const powershellCalls = callsFor('powershell')
    expect(powershellCalls).toHaveLength(1)
    const script = (powershellCalls[0][1] as string[]).join(' ')
    expect(script).toContain('Unregister-ScheduledTask')
    expect(script).toContain('Remove-Item')
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'elevation',
      'Managed elevation deprovisioned',
    )
  })
})

describe('runWindowsElevationOp', () => {
  it('writes a request, parses a BOM-prefixed result, and returns its output', async () => {
    setPlatform('win32')
    setExecFile((command, _args, callback) => {
      if (command === 'schtasks') {
        const requestPath = path.join(elevationRoot, 'elevation-request.json')
        const request = JSON.parse(fs.readFileSync(requestPath, 'utf8')) as {
          request_id: string
          op: string
          script: string | null
        }
        expect(request.op).toBe('restart')
        expect(request.script).toBe('restart script')
        const resultPath = path.join(
          elevationRoot,
          `elevation-result-${request.request_id}.json`,
        )
        fs.writeFileSync(
          resultPath,
          `\uFEFF${JSON.stringify({ exit_code: 0, stdout: 'ok out', stderr: 'err out' })}`,
        )
        callback(null, '', '')
        return
      }
      callback(null, '', '')
    })

    const result = await runWindowsElevationOp('restart', 'restart script')

    expect(result).toEqual({ ok: true, stdout: 'ok out', stderr: 'err out' })
  })

  it('returns a non-zero exit code result and defaults missing fields', async () => {
    setPlatform('win32')
    setExecFile((command, _args, callback) => {
      if (command === 'schtasks') {
        const requestPath = path.join(elevationRoot, 'elevation-request.json')
        const request = JSON.parse(fs.readFileSync(requestPath, 'utf8')) as {
          request_id: string
        }
        fs.writeFileSync(
          path.join(elevationRoot, `elevation-result-${request.request_id}.json`),
          JSON.stringify({ exit_code: 2, stdout: 17 }),
        )
      }
      callback(null, '', '')
    })

    const result = await runWindowsElevationOp('shutdown', null)

    expect(result).toEqual({ ok: false, stdout: '', stderr: '' })
  }, 5000)

  it('returns an error when the request file cannot be written', async () => {
    setPlatform('win32')
    process.env.HOMEPOT_ELEVATION_ROOT = path.join(tempRoot, 'missing-parent', 'nested')

    const result = await runWindowsElevationOp('restart', null)

    expect(result.ok).toBe(false)
    expect(result.error).toContain('could not write the elevation request')
    expect(mocks.execFileImpl).not.toHaveBeenCalled()
  })

  it('removes the request and reports an error when the task cannot be triggered', async () => {
    setPlatform('win32')
    setExecFile((_command, _args, callback) => {
      callback(new Error('task missing'))
    })

    const result = await runWindowsElevationOp('restart', null)

    expect(result.ok).toBe(false)
    expect(result.error).toContain('could not trigger the elevation task')
    expect(fs.existsSync(path.join(elevationRoot, 'elevation-request.json'))).toBe(false)
  })

  it('cleans up and reports a timeout when no result arrives', async () => {
    setPlatform('win32')
    setExecFile((_command, _args, callback) => {
      callback(null, '', '')
    })

    const result = await runWindowsElevationOp('restart', null, 0)

    expect(result).toEqual({
      ok: false,
      stdout: '',
      stderr: '',
      error: 'the elevation request timed out',
    })
    expect(fs.existsSync(path.join(elevationRoot, 'elevation-request.json'))).toBe(false)
  })
})

describe('repairStaleElevationOnStartup', () => {
  it('does nothing outside Windows', async () => {
    setPlatform('linux')
    await repairStaleElevationOnStartup()

    expect(mocks.recordAppEvent).not.toHaveBeenCalled()
    expect(mocks.execFileImpl).not.toHaveBeenCalled()
  })

  it('does nothing when elevation is not provisioned or the task is current', async () => {
    setPlatform('win32')
    await repairStaleElevationOnStartup()
    expect(mocks.recordAppEvent).not.toHaveBeenCalled()

    createInstalledFiles()
    mocks.execFileSyncImpl.mockReturnValue('current')
    await repairStaleElevationOnStartup()
    expect(mocks.recordAppEvent).not.toHaveBeenCalled()
  })

  it('skips repair while a recent cooldown is active', async () => {
    setPlatform('win32')
    createInstalledFiles()
    mocks.execFileSyncImpl.mockImplementation((command: string, args: string[]) => {
      if (command === 'sudo' && args[2] === 'status') return provisionedStatus()
      if (command === 'powershell') return 'stale'
      return 'current'
    })
    const cooldownFile = path.join(os.tmpdir(), 'homepot-elevation-repair-attempt.txt')
    fs.rmSync(cooldownFile, { recursive: true, force: true })
    fs.writeFileSync(cooldownFile, String(Date.now()))

    await repairStaleElevationOnStartup()

    expect(mocks.recordAppEvent).not.toHaveBeenCalled()
    expect(mocks.execFileImpl).not.toHaveBeenCalled()
    fs.rmSync(cooldownFile, { recursive: true, force: true })
  })

  it('repairs a stale task, ignores an old cooldown, and reports failures', async () => {
    setPlatform('win32')
    createInstalledFiles()
    mocks.execFileSyncImpl.mockImplementation((command: string, args: string[]) => {
      if (command === 'sudo' && args[2] === 'status') return provisionedStatus()
      if (command === 'powershell') return 'stale'
      return 'current'
    })
    const cooldownFile = path.join(os.tmpdir(), 'homepot-elevation-repair-attempt.txt')
    fs.rmSync(cooldownFile, { recursive: true, force: true })
    fs.writeFileSync(cooldownFile, String(Date.now() - 25 * 60 * 60 * 1000))

    setExecFile((_command, _args, callback) => callback(null, '', ''))
    await repairStaleElevationOnStartup()

    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'elevation',
      'Elevation task stale or missing; repairing automatically',
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'elevation',
      'Elevation repaired automatically',
    )
    expect(fs.existsSync(cooldownFile)).toBe(false)

    // A failed installer reports the installer's own status and keeps the cooldown.
    writeFile(installStatusPath(), 'denied by owner')
    setExecFile((_command, _args, callback) => callback(new Error('cancelled')))
    await repairStaleElevationOnStartup()

    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'elevation',
      'Elevation auto-repair failed: denied by owner',
    )
    expect(fs.existsSync(cooldownFile)).toBe(true)
    fs.rmSync(cooldownFile, { recursive: true, force: true })
  })

  it('tolerates an unreadable cooldown path and continues repair', async () => {
    setPlatform('win32')
    createInstalledFiles()
    mocks.execFileSyncImpl.mockImplementation((command: string, args: string[]) => {
      if (command === 'sudo' && args[2] === 'status') return provisionedStatus()
      if (command === 'powershell') return 'stale'
      return 'current'
    })
    const cooldownFile = path.join(os.tmpdir(), 'homepot-elevation-repair-attempt.txt')
    fs.rmSync(cooldownFile, { recursive: true, force: true })
    fs.mkdirSync(cooldownFile)

    setExecFile((_command, _args, callback) => callback(null, '', ''))
    await repairStaleElevationOnStartup()

    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'elevation',
      'Elevation repaired automatically',
    )
    fs.rmSync(cooldownFile, { recursive: true, force: true })
  })
})

describe('runPosixElevationOp', () => {
  it('runs a fixed helper op with sudo -n and returns stdout', async () => {
    setPlatform('darwin')
    createInstalledFiles()
    setExecFile((command, args, callback) => {
      expect(command).toBe('sudo')
      expect(args).toEqual(['-n', installedCtl(), 'wake-agent-service'])
      callback(null, 'done', '')
    })

    await expect(runPosixElevationOp('wake-agent-service')).resolves.toEqual({
      ok: true,
      stdout: 'done',
      stderr: '',
    })
  })

  it('reports missing helper, Windows, and helper error output', async () => {
    setPlatform('win32')
    expect(await runPosixElevationOp('wake-agent-service')).toMatchObject({
      ok: false,
      error: 'POSIX elevation is not available on Windows',
    })

    setPlatform('linux')
    expect(await runPosixElevationOp('wake-agent-service')).toMatchObject({
      ok: false,
      error: expect.stringContaining('homepot-ctl is not installed'),
    })

    createInstalledFiles()
    setExecFile((_command, _args, callback) => {
      callback(Object.assign(new Error('exit 1'), { stderr: 'denied\n' }), '', 'denied\n')
    })
    await expect(runPosixElevationOp('install-agent-service', ['/tmp/x.plist'])).resolves.toEqual({
      ok: false,
      stdout: '',
      stderr: 'denied\n',
      error: 'denied',
    })
  })
})
