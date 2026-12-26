import fs from 'node:fs'
import path from 'node:path'
import { spawn, type ChildProcess } from 'node:child_process'
import { recordAppEvent, safeError, safeLog } from './appLog'
import { findPython, getProjectRoot, packagedBinary } from './appPaths'
import {
  EMULATOR_DIR,
  ensureCredentialsDir,
  readCredentialsFile,
  writeCredentialsFile,
} from './credentials'
import { appendDeviceLog, deviceLogFile, removeDeviceLogs } from './deviceLogs'

interface EmulatorFileConfig {
  emulator_type?: string
  device_name?: string
  os_details?: string
}

interface EmulatorProfile {
  emulator_type: string
  os_details: string
  device_type: string
  mock_mac: string
}

const EMULATOR_PROFILES: Record<string, EmulatorProfile> = {
  linux_pos: { emulator_type: 'linux_pos', os_details: 'Linux 6.8.0 (Debian 12)', device_type: 'pos_terminal', mock_mac: '02:42:ac:11:00:02' },
  android_pos: { emulator_type: 'android_pos', os_details: 'Android 14', device_type: 'pos_terminal', mock_mac: '02:42:ac:11:00:03' },
  windows_pos: { emulator_type: 'windows_pos', os_details: 'Windows 11', device_type: 'pos_terminal', mock_mac: '02:42:ac:11:00:04' },
  macos_pos: { emulator_type: 'macos_pos', os_details: 'macOS 14', device_type: 'pos_terminal', mock_mac: '02:42:ac:11:00:05' },
  ios_pos: { emulator_type: 'ios_pos', os_details: 'iOS 17', device_type: 'tablet', mock_mac: '02:42:ac:11:00:06' },
}

function emulatorProfile(emulatorType: string): EmulatorProfile {
  return EMULATOR_PROFILES[emulatorType] ?? EMULATOR_PROFILES.linux_pos
}

function inferEmulatorType(osDetails?: string): string {
  const value = (osDetails ?? '').toLowerCase()
  if (value.includes('android')) return 'android_pos'
  if (value.includes('windows')) return 'windows_pos'
  if (value.includes('mac')) return 'macos_pos'
  if (value.includes('ios')) return 'ios_pos'
  return 'linux_pos'
}

let emulatorProcess: ChildProcess | null = null
let emulatorDeviceId: string | null = null
// Recent stderr lines from the emulator process, surfaced in the setup error
// when the emulator fails to start (e.g. missing python/httpx).
let emulatorStderr: string[] = []

export interface EmulatorStartConfig {
  emulatorType: string
  backendUrl: string
  siteId: string
  bootstrapKey: string
  deviceName: string
  mockMac?: string
  mockIp?: string
  mockHostname?: string
}

function latestEmulatorCredentialFile(): string | null {
  ensureCredentialsDir()
  if (!fs.existsSync(EMULATOR_DIR)) return null

  let candidate: string | null = null
  let bestMtime = -1
  for (const entry of fs.readdirSync(EMULATOR_DIR)) {
    // Emulator credential files are <device>.json (device_id + api_key);
    // skip the <device>-config.json files written by emulator:start.
    if (!entry.endsWith('.json') || entry.endsWith('-config.json')) continue
    const filePath = path.join(EMULATOR_DIR, entry)
    const stat = fs.statSync(filePath)
    if (stat.isDirectory()) continue
    if (stat.mtimeMs > bestMtime) {
      bestMtime = stat.mtimeMs
      candidate = filePath
    }
  }
  return candidate
}

/**
 * Adopt an already-provisioned emulator device so a plain launch bypasses the
 * Setup wizard and lands on Home.
 *
 * When a device is created outside this app (e.g. via scripts/start-emulator.sh),
 * its credentials live only in the emulator stash (~/.homepot/emulators/<name>.json,
 * written by pos_engine.py). With no ~/.homepot/credentials file the app would
 * otherwise boot into Setup despite a device existing on the Dashboard. If a
 * credentials file is absent and a valid emulator credential file is present,
 * promote the most recently written one into the app credentials so routing
 * treats the app as provisioned.
 */
function adoptedEmulatorCredentials(
  emulatorCreds: Record<string, string>,
): Record<string, string> {
  return {
    device_id: emulatorCreds.device_id,
    api_key: emulatorCreds.api_key,
    device_name: emulatorCreds.device_name ?? '',
    device_type: emulatorCreds.device_type ?? 'pos_terminal',
    device_os: emulatorCreds.os_details ?? '',
    site_id: emulatorCreds.site_id ?? '',
    enrollment_method: 'emulated',
  }
}

function emulatorDisplayName(emulatorCreds: Record<string, string>): string {
  return emulatorCreds.device_name || emulatorCreds.device_id
}

export function adoptExistingEmulatorDevice(): void {
  if (Object.keys(readCredentialsFile()).length > 0) return

  const candidate = latestEmulatorCredentialFile()
  if (!candidate) return

  try {
    const emulatorCreds = JSON.parse(fs.readFileSync(candidate, 'utf-8')) as Record<string, string>
    if (!emulatorCreds.device_id || !emulatorCreds.api_key) return
    writeCredentialsFile(adoptedEmulatorCredentials(emulatorCreds))
    const displayName = emulatorDisplayName(emulatorCreds)
    safeLog(`[emulator] Adopted persisted device ${displayName}`)
    recordAppEvent('info', 'setup', `Adopted existing emulated device (${displayName})`)
  } catch (error) {
    safeError(`[emulator] Failed to adopt persisted device: ${String(error)}`)
  }
}

function startEmulatorProcess(emulatorType: string, configPath: string): void {
  const projectRoot = getProjectRoot()
  const emulatorBinary = packagedBinary('homepot-emulator')

  let command: string
  let args: string[]
  let cwd: string | undefined

  if (emulatorBinary) {
    // Packaged apps ship a frozen dispatcher that maps emulator_type → wrapper.
    command = emulatorBinary
    args = ['--config', configPath]
    cwd = undefined
  } else {
    const emulatorScript = path.join(projectRoot, 'emulators', `${emulatorType}_emulator.py`)
    if (!fs.existsSync(emulatorScript)) {
      throw new Error(`Emulator script not found: ${emulatorScript}`)
    }
    const pythonExe = findPython(projectRoot)
    command = pythonExe
    args = ['-u', emulatorScript, '--config', configPath]
    cwd = projectRoot
  }

  emulatorStderr = []
  const deviceSlug = path.basename(configPath).replace(/-config\.json$/, '')
  const logFile = deviceLogFile(deviceSlug, 'emulator')
  const child = spawn(command, args, {
    cwd,
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  emulatorProcess = child

  child.stdout?.on('data', (data: Buffer) => {
    const lines = data.toString().split('\n').filter(Boolean)
    for (const line of lines) {
      safeLog(`[emulator] ${line}`)
      appendDeviceLog(logFile, 'emulator', line)
    }
  })

  child.stderr?.on('data', (data: Buffer) => {
    const lines = data.toString().split('\n').filter(Boolean)
    for (const line of lines) {
      safeError(`[emulator:err] ${line}`)
      appendDeviceLog(logFile, 'emulator:err', line)
    }
    emulatorStderr = [...emulatorStderr, ...lines].slice(-15)
  })

  child.on('error', (error) => {
    recordAppEvent('error', 'emulator', `Device emulator process error: ${error.message}`)
  })

  child.on('exit', (code) => {
    safeLog(`[emulator] exited with code ${code}`)
    recordAppEvent(code === 0 ? 'info' : 'error', 'emulator', `Device emulator exited with code ${code ?? 'unknown'}`)
    if (emulatorProcess === child) {
      emulatorProcess = null
      emulatorDeviceId = null
    }
  })
}

export function killEmulator(): void {
  if (!emulatorProcess) return
  recordAppEvent('info', 'emulator', 'Stopping device emulator')
  const processToKill = emulatorProcess
  try {
    processToKill.kill('SIGTERM')
    const killed = processToKill.killed
    emulatorProcess = null
    emulatorDeviceId = null
    if (!killed) {
      setTimeout(() => {
        try { processToKill.kill('SIGKILL') } catch { /* ignore */ }
      }, 3000)
    }
  } catch {
    emulatorProcess = null
    emulatorDeviceId = null
  }
}

function pollForCredentials(credsPath: string, timeoutMs: number): Promise<Record<string, string> | null> {
  return new Promise((resolve) => {
    const start = Date.now()
    const poll = () => {
      if (fs.existsSync(credsPath)) {
        try {
          const data = JSON.parse(fs.readFileSync(credsPath, 'utf-8'))
          if (data.device_id && data.api_key) {
            resolve(data)
            return
          }
        } catch { /* file may still be being written */ }
      }
      // Abort early if the emulator process has already exited (e.g. a python
      // import failure like missing httpx) so the error surfaces immediately
      // instead of waiting out the timeout.
      if (!emulatorProcess) {
        resolve(null)
        return
      }
      if (Date.now() - start >= timeoutMs) {
        resolve(null)
        return
      }
      setTimeout(poll, 500)
    }
    poll()
  })
}

export async function startEmulator(config: EmulatorStartConfig): Promise<{ deviceId: string; apiKey: string }> {
  recordAppEvent('info', 'emulator', `Starting ${config.emulatorType} device emulator`)
  if (emulatorProcess) {
    killEmulator()
  }

  const profile = emulatorProfile(config.emulatorType)

  const tempConfig = {
    emulator_type: config.emulatorType,
    backend_url: config.backendUrl,
    site_id: config.siteId,
    bootstrap_key: config.bootstrapKey,
    device_name: config.deviceName,
    device_type: profile.device_type,
    os_details: profile.os_details,
    mock_mac: config.mockMac ?? profile.mock_mac,
    mock_ip: config.mockIp ?? '192.168.1.100',
    mock_hostname: config.mockHostname ?? config.deviceName,
    heartbeat_interval_seconds: 10,
    telemetry_interval_seconds: 15,
    command_poll_interval_seconds: 15,
    // The app's device experience should not randomly simulate command/push
    // failures (the failure rate is a standalone start-emulator.sh testing
    // knob); the wake-up must fire reliably so commands are pulled instantly.
    command_failure_rate: 0,
    // Poll the pending-push queue frequently so a command wake-up is
    // discovered quickly (near-instant pull) instead of the default 15s.
    push_poll_interval_seconds: 2,
    permission_consent_mode: 'external',
  }

  ensureCredentialsDir()
  if (!fs.existsSync(EMULATOR_DIR)) {
    fs.mkdirSync(EMULATOR_DIR, { recursive: true, mode: 0o700 })
  }

  const configPath = path.join(EMULATOR_DIR, `${config.deviceName}-config.json`)
  fs.writeFileSync(configPath, JSON.stringify(tempConfig, null, 2), { mode: 0o600 })

  const credsPath = path.join(EMULATOR_DIR, `${config.deviceName}.json`)
  if (fs.existsSync(credsPath)) {
    fs.unlinkSync(credsPath)
  }

  try {
    startEmulatorProcess(config.emulatorType, configPath)
  } catch (error) {
    recordAppEvent('error', 'emulator', `Device emulator failed to start: ${error instanceof Error ? error.message : 'unknown error'}`)
    throw error
  }

  const creds = await pollForCredentials(credsPath, 30_000)
  if (!creds) {
    killEmulator()
    const stderr = emulatorStderr.join('\n')
    recordAppEvent('error', 'setup', 'Device emulator setup timed out')
    const detail = stderr
      ? ` Emulator output: ${stderr.slice(0, 500)}`
      : ' The emulator did not provision within 30 seconds.'
    throw new Error(`Device emulator failed to start.${detail}`)
  }

  emulatorDeviceId = creds.device_id
  recordAppEvent('info', 'emulator', 'Device emulator started successfully')
  return { deviceId: creds.device_id, apiKey: creds.api_key }
}

export function stopEmulator(): boolean {
  killEmulator()
  return true
}

export function cleanupEmulator(): number {
  // Delete persisted emulator stash files (~/.homepot/emulators/<device>.json
  // and <device>-config.json) so an unpaired device is not re-adopted on the
  // next launch (see adoptExistingEmulatorDevice). Also drop that device's
  // stdout/stderr log files.
  ensureCredentialsDir()
  let removed = 0
  if (fs.existsSync(EMULATOR_DIR)) {
    for (const entry of fs.readdirSync(EMULATOR_DIR)) {
      if (!entry.endsWith('.json')) continue
      try {
        fs.unlinkSync(path.join(EMULATOR_DIR, entry))
        removed += 1
      } catch {
        // Best-effort cleanup; ignore files that cannot be removed.
      }
    }
  }
  removed += removeDeviceLogs('emulator')
  if (removed > 0) {
    recordAppEvent('info', 'emulator', `Cleaned up ${removed} emulator stash file(s) after unpair`)
  }
  return removed
}

export function getEmulatorStatus(): { running: boolean; pid: number | null; deviceId: string | null } {
  return {
    running: emulatorProcess !== null,
    pid: emulatorProcess?.pid ?? null,
    deviceId: emulatorDeviceId,
  }
}

export function resumePersistedEmulator(): void {
  const credentials = readCredentialsFile()
  const deviceName = credentials.device_name
  if (credentials.enrollment_method !== 'emulated' || !credentials.device_id || !deviceName) {
    return
  }

  const configPath = path.join(EMULATOR_DIR, `${deviceName}-config.json`)
  const emulatorCredentialsPath = path.join(EMULATOR_DIR, `${deviceName}.json`)
  if (!fs.existsSync(configPath) || !fs.existsSync(emulatorCredentialsPath)) {
    console.warn(`[emulator] Cannot resume ${deviceName}: saved config or credentials are missing`)
    recordAppEvent('warning', 'emulator', 'Saved device emulator could not resume because local files are missing')
    return
  }

  try {
    const config = JSON.parse(fs.readFileSync(configPath, 'utf-8')) as EmulatorFileConfig
    const emulatorType = config.emulator_type ?? inferEmulatorType(config.os_details)
    startEmulatorProcess(emulatorType, configPath)
    emulatorDeviceId = credentials.device_id
    safeLog(`[emulator] Resumed ${deviceName} (${emulatorDeviceId})`)
    recordAppEvent('info', 'emulator', 'Saved device emulator resumed successfully')
  } catch (error) {
    safeError(`[emulator] Failed to resume ${deviceName}: ${String(error)}`)
    recordAppEvent('error', 'emulator', `Saved device emulator failed to resume: ${error instanceof Error ? error.message : 'unknown error'}`)
  }
}
