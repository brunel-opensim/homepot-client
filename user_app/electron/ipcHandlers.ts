import { app, ipcMain } from 'electron'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import { MAX_APP_LOG_ENTRIES, readAppLog, recordAppEvent } from './appLog'
import {
  getOrCreateDeviceIdentity,
  CREDENTIALS_FILE,
  AGENT_DIR,
  ensureCredentialsDir,
  readCredentialsFile,
  writeCredentialsFile,
} from './credentials'
import { removeDeviceLogs } from './deviceLogs'
import {
  cleanupEmulator,
  getEmulatorStatus,
  startEmulator,
  stopEmulator,
  type EmulatorStartConfig,
} from './emulator'
import {
  agentServiceInstalled,
  agentServiceRunning,
  ensureAgentService,
  removeAgentService,
  startServiceCommandExecutor,
} from './agentService'
import {
  getAgentLocalHealth,
  getAgentProcessPid,
  isAgentChildRunning,
  killAgent,
  resetAgentCrashLoop,
  startAgentProcess,
  writeAgentConfig,
} from './agentRuntime'
import {
  deprovisionManagedElevation,
  elevationSupported,
  installManagedElevation,
  managedElevationStatus,
} from './managedElevation'
import { getUpdateSnapshot, performUpdateCheck, runOneShotUpdate } from './updater'
import type { LinuxAutostartEnvironment, MacLaunchAgentEnvironment } from './launchAtLogin'

interface IpcHandlerDeps {
  linuxAutostartEnv: () => LinuxAutostartEnvironment
  linuxAutostartSupported: () => boolean
  isLinuxAutostartEnabled: (env: LinuxAutostartEnvironment) => boolean
  macLaunchAgentEnv: () => MacLaunchAgentEnvironment
  macLaunchAgentSupported: () => boolean
  isMacLaunchAgentEnabled: (env: MacLaunchAgentEnvironment) => boolean
  desktopLoginItemOptions?: () => Electron.LoginItemSettingsOptions | undefined
  setLaunchAtLogin: (openAtLogin: boolean) => boolean
  recordLaunchAtLoginPreference?: (enabled: boolean) => void
}

function readMacProductVersion(): string | undefined {
  if (process.platform !== 'darwin') return undefined
  try {
    const version = execFileSync('/usr/bin/sw_vers', ['-productVersion'], {
      encoding: 'utf8',
      timeout: 2000,
    }).trim()
    return /^\d+(?:\.\d+)*$/.test(version) ? version : undefined
  } catch {
    return undefined
  }
}

function readDeviceDna(): {
  hostname: string
  platform: NodeJS.Platform
  release: string
  mac: string
  ip: string
  productVersion?: string
} {
  const productVersion = readMacProductVersion()
  const interfaces = os.networkInterfaces()
  let mac = '00:00:00:00:00:00'
  let ip = '127.0.0.1'
  for (const iface of Object.values(interfaces)) {
    if (!iface) continue
    for (const addr of iface) {
      if (!addr.internal && addr.family === 'IPv4') {
        mac = addr.mac
        ip = addr.address
        break
      }
    }
    if (mac !== '00:00:00:00:00:00') break
  }
  return {
    hostname: os.hostname(),
    platform: os.platform(),
    release: os.release(),
    mac,
    ip,
    ...(productVersion ? { productVersion } : {}),
  }
}

export function registerIpcHandlers(deps: IpcHandlerDeps): void {
  ipcMain.handle('credentials:save', (_event, data: Record<string, string>) => {
    writeCredentialsFile(data)
    recordAppEvent('info', 'setup', 'Device setup completed successfully')
    return true
  })

  ipcMain.handle('credentials:getAll', () => {
    return readCredentialsFile()
  })

  ipcMain.handle('credentials:get', (_event, key: string) => {
    const data = readCredentialsFile()
    return data[key] ?? null
  })

  ipcMain.handle('credentials:clear', () => {
    ensureCredentialsDir()
    try {
      if (fs.existsSync(CREDENTIALS_FILE)) {
        fs.unlinkSync(CREDENTIALS_FILE)
      }
    } catch {
      // Clearing an already unavailable credentials file is idempotent.
    }
    return true
  })

  ipcMain.handle('credentials:isProvisioned', () => {
    const data = readCredentialsFile()
    return !!data.device_id
  })

  ipcMain.handle('device:identity', () => {
    return getOrCreateDeviceIdentity()
  })

  ipcMain.handle('device:dna', () => readDeviceDna())

  ipcMain.handle('app:getVersion', () => {
    return app.getVersion()
  })

  // --- Launch at login ------------------------------------------------------
  // Registers a login item so the OS launches the app after sign-in, letting
  // the agent resume without the operator opening it manually. Only packaged
  // builds can register meaningfully (dev runs would bind the raw electron
  // binary), so the toggle is only surfaced when `supported` is true.

  ipcMain.handle('app:getLoginItemSettings', () => {
    if (process.platform === 'linux') {
      const supported = deps.linuxAutostartSupported()
      return {
        enabled: supported && deps.isLinuxAutostartEnabled(deps.linuxAutostartEnv()),
        supported,
      }
    }
    if (process.platform === 'darwin' && deps.macLaunchAgentSupported()) {
      return {
        enabled: deps.isMacLaunchAgentEnabled(deps.macLaunchAgentEnv()),
        supported: true,
      }
    }
    try {
      const settings = app.getLoginItemSettings(deps.desktopLoginItemOptions?.())
      return { enabled: Boolean(settings.openAtLogin), supported: app.isPackaged }
    } catch (error) {
      recordAppEvent('error', 'settings', `Failed to read launch-at-login setting: ${String(error)}`)
      return { enabled: false, supported: false }
    }
  })

  ipcMain.handle('app:setLoginItemSettings', (_event, openAtLogin: boolean) => {
    const ok = deps.setLaunchAtLogin(Boolean(openAtLogin))
    let enabled = Boolean(openAtLogin)
    if (process.platform === 'linux') {
      enabled = deps.linuxAutostartSupported() && deps.isLinuxAutostartEnabled(deps.linuxAutostartEnv())
    } else if (process.platform === 'darwin' && deps.macLaunchAgentSupported()) {
      enabled = deps.isMacLaunchAgentEnabled(deps.macLaunchAgentEnv())
    }
    if (ok) deps.recordLaunchAtLoginPreference?.(enabled)
    recordAppEvent('info', 'settings', `Launch at login ${enabled ? 'enabled' : 'disabled'}`)
    return { enabled, ok }
  })

  // --- Update checks ---------------------------------------------------------
  // Packaged builds update through electron-updater (requires app-update.yml +
  // a publish provider). Source checkouts update from their own git repo.
  // 'none' reports disabled with a reason instead of a silent dead end.

  ipcMain.handle('app:checkForUpdates', async () => {
    return performUpdateCheck()
  })

  // One-shot update: check, download, and restart-to-install in a single action.
  // The background auto-check stays check-only; only this handler and the
  // `update_app` command arm the auto-install path via `installOnDownload`.
  ipcMain.handle('app:updateNow', async () => {
    return runOneShotUpdate()
  })

  ipcMain.handle('app:getUpdateState', () => {
    return getUpdateSnapshot()
  })

  ipcMain.handle('app:getRecentLogs', (_event, requestedLimit = MAX_APP_LOG_ENTRIES) => {
    const limit = Math.max(1, Math.min(MAX_APP_LOG_ENTRIES, Number(requestedLimit) || MAX_APP_LOG_ENTRIES))
    return readAppLog().slice(-limit).reverse()
  })

  ipcMain.handle('emulator:start', async (_event, config: EmulatorStartConfig) => {
    return startEmulator(config)
  })

  ipcMain.handle('emulator:stop', async () => stopEmulator())

  ipcMain.handle('emulator:cleanup', async () => cleanupEmulator())

  ipcMain.handle('emulator:status', async () => getEmulatorStatus())

  ipcMain.handle('agent:start', async () => {
    recordAppEvent('info', 'agent', 'Starting on-device agent')
    // Re-enrolment must restart the agent so it picks up the freshly issued
    // device credentials. Without this, a stale agent started under the
    // previous device id keeps heartbeating with the old credentials forever
    // (startAgentProcess no-ops when an agent is already running), and the
    // backend rejects it with 401/404 while the new device never comes online.
    killAgent()
    // A manual (re-)start gets a fresh crash budget; only automatic restarts
    // after an unexpected exit count toward the crash-loop limit.
    resetAgentCrashLoop()
    const started = startAgentProcess()
    return { started }
  })

  ipcMain.handle('agent:status', async () => {
    const serviceMode = agentServiceRunning(true)
    const childHealth = getAgentLocalHealth()
    return {
      // A service-owned agent has no child pid, so `running` must reflect the
      // service too or the UI would report a healthy device as stopped.
      running: serviceMode || isAgentChildRunning(),
      pid: getAgentProcessPid(),
      mode: serviceMode ? 'service' : 'child',
      localHealth: serviceMode ? 'healthy' : childHealth.status,
      healthy: serviceMode ? true : childHealth.healthy,
      lastHeartbeatAt: serviceMode ? null : childHealth.lastHeartbeatAt,
    }
  })

  ipcMain.handle('agent:stop', async () => {
    // A service-owned agent cannot be stopped from the app: it is not our
    // child. Stopping it means stopping the Windows service from the OS.
    if (agentServiceRunning(true)) {
      recordAppEvent(
        'warning',
        'agent',
        'The agent is run by the HomepotAgent service; stop the service to stop the agent',
      )
      return false
    }
    killAgent()
    return true
  })

  ipcMain.handle('agent:cleanup', async () => {
    // Delete persisted on-device agent files so an unpaired real device is not
    // re-adopted from a stale config. The config is regenerated from the stored
    // credentials on the next agent start (writeAgentConfig), so removing it is
    // safe. Also drop that device's stdout/stderr log files.
    let removed = 0
    // The boot-time service must go first: it is a SYSTEM service that would
    // otherwise keep starting an agent for a device that was just unpaired.
    if (agentServiceInstalled()) {
      if (await removeAgentService()) removed += 1
    }
    if (fs.existsSync(AGENT_DIR)) {
      try {
        // ~/.homepot/agent holds only agent-config.json; remove the whole dir.
        fs.rmSync(AGENT_DIR, { recursive: true, force: true })
        removed += 1
      } catch {
        // Best-effort cleanup; ignore files that cannot be removed.
      }
    }
    removed += removeDeviceLogs('agent')
    if (removed > 0) {
      recordAppEvent('info', 'agent', 'Cleaned up persisted agent files after unpair')
    }
    return removed
  })

  ipcMain.handle('elevation:supported', () => elevationSupported())

  ipcMain.handle('elevation:status', () => managedElevationStatus())

  ipcMain.handle('elevation:install', async () => {
    const result = await installManagedElevation()
    if (result.installed) {
      // Manage was just granted: install/start the boot-time service right away
      // instead of waiting for the next app launch, then hand the running agent
      // over to service mode so no second agent is spawned.
      const service = await ensureAgentService()
      if (service.installed && agentServiceRunning(true)) {
        killAgent()
        writeAgentConfig({ serviceMode: true })
        startServiceCommandExecutor()
      }
    }
    return result
  })

  ipcMain.handle('elevation:deprovision', async () => {
    // Explicit teardown only; revoking "Manage device" updates backend
    // consent without calling this, and keeps the device connected.
    // Remove the boot-time service first: unregistering the elevation task
    // would leave no way to stop a SYSTEM service afterwards.
    await removeAgentService()
    const result = await deprovisionManagedElevation()
    // Explicit deprovision must not unenrol the device. The SYSTEM service is
    // gone, so resume the unprivileged child-process agent with the same
    // credentials (Monitor-only access continues from the device-user context).
    const credentials = readCredentialsFile()
    if (
      credentials.device_id &&
      credentials.api_key &&
      credentials.enrollment_method !== 'emulated'
    ) {
      resetAgentCrashLoop()
      startAgentProcess()
    }
    return result
  })
}
