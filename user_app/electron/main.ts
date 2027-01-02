import {
  app,
  autoUpdater as nativeAutoUpdater,
  BrowserWindow,
  Tray,
  Menu,
  nativeImage,
  powerMonitor,
  screen,
} from 'electron'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { getAppLogFile, recordAppEvent } from './appLog'
import { applySourceAppIcon, getAssetPath, getSourceResourcePath } from './appPaths'
import {
  agentServiceInstalled,
  clearServiceUpdateInProgress,
  configureAgentService,
  ensureAgentService,
  markServiceUpdateInProgress,
  stopAgentServiceForUpdate,
} from './agentService'
import {
  configureAgentRuntime,
  handleSystemResume,
  handleSystemSuspend,
  killAgent,
  migrateAgentConfigToMachineRoot,
  resetAgentCrashLoop,
  startAgentHangWatcher,
  startAgentProcess,
  startDeviceAgentIfProvisioned,
  wakeAgent,
  writeAgentConfig,
} from './agentRuntime'
import { startNetworkChangeWatcher } from './networkMonitor'
import { adoptExistingEmulatorDevice, killEmulator, resumePersistedEmulator } from './emulator'
import { registerIpcHandlers } from './ipcHandlers'
import {
  isLinuxAutostartEnabled,
  isMacLaunchAgentEnabled,
  linuxAutostartEntryExists,
  readLaunchAtLoginPreference,
  setLinuxAutostart,
  setMacLaunchAgent,
  syncLinuxAutostartExecutable,
  syncMacLaunchAgentExecutable,
  writeLaunchAtLoginPreference,
  type LinuxAutostartEnvironment,
  type MacLaunchAgentEnvironment,
} from './launchAtLogin'
import { repairStaleElevationOnStartup } from './managedElevation'
import {
  configureUpdater,
  getAvailableUpdateVersion,
  maybeRunAutoUpdateCheck,
  quitAndInstallUpdate,
  scheduleAutoUpdateChecks,
  UPDATE_FOCUS_MIN_GAP_MS,
} from './updater'
import {
  boundsFitWorkArea,
  centeredWindowBounds,
  clampWindowBounds,
  MIN_WINDOW_HEIGHT,
  MIN_WINDOW_WIDTH,
  PREFERRED_WINDOW_HEIGHT,
  PREFERRED_WINDOW_WIDTH,
} from './windowBounds'

const __dirname = path.dirname(fileURLToPath(import.meta.url))

const hasSingleInstanceLock = app.requestSingleInstanceLock()

let mainWindow: BrowserWindow | null = null
let tray: Tray | null = null
// Set once a genuine quit (Cmd+Q / app.quit) is in progress so the window
// close-to-tray handler below does not swallow it.
let isQuitting = false

// Electron's native autoUpdater.quitAndInstall() closes every window before it
// emits the app's 'before-quit' event, and signals the update-driven quit with
// this updater event instead. Treat it as a genuine quit or the close-to-tray
// handler blocks the window close and the update installation never starts.
if (typeof nativeAutoUpdater?.on === 'function') {
  nativeAutoUpdater.on('before-quit-for-update', () => {
    isQuitting = true
  })
}

// Last tray/badge representation applied, so download-progress events do not
// rebuild the tray menu on every percentage point.
let trayIndicatorKey = ''

/**
 * Enable/disable launch-at-login so the OS starts the app after sign-in.
 *
 * - macOS/Windows: Electron login item.
 * - Linux: XDG autostart desktop entry (`~/.config/autostart/`), using the
 *   persistent AppImage path when running from an AppImage and `--hidden` so
 *   the app starts in the tray.
 *
 * Packaged builds only. A dev checkout would otherwise register the raw
 * electron binary with no project to open, so the running executable is
 * registered with the project as an arg (Windows only — macOS login items
 * always launch the app bundle and ignore path/args).
 */
function linuxAutostartEnv(): LinuxAutostartEnvironment {
  return {
    home: os.homedir(),
    configHome: process.env.XDG_CONFIG_HOME,
    executablePath: process.execPath,
    appImagePath: process.env.APPIMAGE,
  }
}

function linuxAutostartSupported(): boolean {
  return process.platform === 'linux' && app.isPackaged
}

function setLinuxLaunchAtLogin(openAtLogin: boolean): boolean {
  if (!linuxAutostartSupported()) return false
  const result = setLinuxAutostart(Boolean(openAtLogin), linuxAutostartEnv())
  if (!result.ok) {
    recordAppEvent(
      'error',
      'settings',
      `Failed to update launch-at-login setting: ${result.error ?? 'unknown error'}`,
    )
  }
  return result.ok
}

function macLaunchAgentEnv(): MacLaunchAgentEnvironment {
  return {
    home: os.homedir(),
    uid: process.getuid?.(),
    executablePath: process.execPath,
    launchdManaged: process.env.HOMEPOT_LAUNCH_AGENT === '1',
  }
}

function macLaunchAgentSupported(): boolean {
  return process.platform === 'darwin' && app.isPackaged
}

function legacyMacLoginItemEnabled(): boolean | null {
  try {
    return Boolean(app.getLoginItemSettings().openAtLogin)
  } catch (error) {
    recordAppEvent('warning', 'settings', `Failed to read legacy macOS login item: ${String(error)}`)
    return null
  }
}

function clearLegacyMacLoginItem(): void {
  try {
    app.setLoginItemSettings({ openAtLogin: false })
  } catch (error) {
    recordAppEvent('warning', 'settings', `Failed to remove legacy macOS login item: ${String(error)}`)
  }
}

function setMacLaunchAtLogin(openAtLogin: boolean): boolean {
  if (!macLaunchAgentSupported()) return false
  const result = setMacLaunchAgent(Boolean(openAtLogin), macLaunchAgentEnv())
  if (!result.ok) {
    recordAppEvent(
      'error',
      'settings',
      `Failed to update launch-at-login setting: ${result.error ?? 'unknown error'}`,
    )
    return false
  }
  // Older releases registered an Electron login item; the LaunchAgent is now
  // the source of truth for Start at login, so clear any stale legacy entry.
  if (legacyMacLoginItemEnabled() === true) {
    clearLegacyMacLoginItem()
  }
  return true
}

const WINDOWS_HIDDEN_LOGIN_ARGS = ['--hidden']

function desktopLoginItemOptions(): Electron.LoginItemSettingsOptions | undefined {
  if (process.platform !== 'win32') return undefined
  if (app.isPackaged) {
    return { path: process.execPath, args: [...WINDOWS_HIDDEN_LOGIN_ARGS] }
  }
  return { path: process.execPath, args: [app.getAppPath()] }
}

function setDesktopLaunchAtLogin(openAtLogin: boolean): boolean {
  try {
    const settings: Electron.Settings = { openAtLogin: Boolean(openAtLogin) }
    if (process.platform === 'win32') {
      if (app.isPackaged) {
        settings.args = [...WINDOWS_HIDDEN_LOGIN_ARGS]
      } else {
        settings.path = process.execPath
        settings.args = [app.getAppPath()]
      }
    } else if (!app.isPackaged) {
      settings.path = process.execPath
      settings.args = [app.getAppPath()]
    }
    app.setLoginItemSettings(settings)
    return true
  } catch (error) {
    recordAppEvent('error', 'settings', `Failed to update launch-at-login setting: ${String(error)}`)
    return false
  }
}

function setLaunchAtLogin(openAtLogin: boolean): boolean {
  if (process.platform === 'linux') {
    return setLinuxLaunchAtLogin(openAtLogin)
  }
  if (macLaunchAgentSupported()) {
    return setMacLaunchAtLogin(openAtLogin)
  }
  return setDesktopLaunchAtLogin(openAtLogin)
}

function isLaunchAtLoginEnabled(): boolean {
  if (linuxAutostartSupported()) {
    return isLinuxAutostartEnabled(linuxAutostartEnv())
  }
  if (macLaunchAgentSupported()) {
    return isMacLaunchAgentEnabled(macLaunchAgentEnv())
  }
  try {
    return Boolean(app.getLoginItemSettings(desktopLoginItemOptions()).openAtLogin)
  } catch (error) {
    recordAppEvent('warning', 'settings', `Failed to read launch-at-login setting: ${String(error)}`)
    return false
  }
}

function persistLaunchAtLoginPreference(enabled: boolean): void {
  const result = writeLaunchAtLoginPreference(enabled)
  if (!result.ok) {
    recordAppEvent(
      'warning',
      'settings',
      `Could not save launch-at-login preference: ${result.error ?? 'unknown error'}`,
    )
  }
}

if (!hasSingleInstanceLock) {
  app.quit()
}

app.on('second-instance', () => {
  recordAppEvent('warning', 'application', 'Another launch was redirected to the running application')
  mainWindow?.show()
  mainWindow?.focus()
})

let hiddenLoginLaunch = false
let stopNetworkWatcher: (() => void) | null = null

function startResilienceWatchers(): void {
  powerMonitor.on('suspend', () => {
    handleSystemSuspend()
  })
  powerMonitor.on('resume', () => {
    handleSystemResume()
  })
  powerMonitor.on('unlock-screen', () => {
    wakeAgent('unlock-screen')
  })
  stopNetworkWatcher = startNetworkChangeWatcher(() => {
    recordAppEvent('info', 'agent', 'Network interface changed; waking device agent')
    wakeAgent('network-change')
  })
}

function sourceWindowIcon(): string | null {
  if (app.isPackaged) return null
  const iconParts = process.platform === 'win32' ? ['windows', 'icon.ico'] : ['icon.png']
  return getSourceResourcePath('resources', ...iconParts)
}

/**
 * Install a menu without the default View zoom/reload/fullscreen roles so the
 * renderer cannot be stretched or exit its bounded frame from the menu bar.
 */
function configureApplicationMenu(): void {
  if (process.platform === 'darwin') {
    Menu.setApplicationMenu(
      Menu.buildFromTemplate([
        { role: 'appMenu' },
        { role: 'editMenu' },
        {
          label: 'Window',
          submenu: [{ role: 'minimize' }, { role: 'close' }],
        },
      ]),
    )
    return
  }
  Menu.setApplicationMenu(null)
}

const ZOOM_SHORTCUT_KEYS = new Set(['+', '=', '-', '_', '0'])

/** Keep the renderer at 100% so display or keyboard zoom cannot stretch the UI. */
function lockWindowZoom(window: BrowserWindow): void {
  const contents = window.webContents
  void Promise.resolve(contents.setVisualZoomLevelLimits(1, 1)).catch(() => {})
  contents.setZoomFactor(1)
  contents.on('zoom-changed', () => {
    contents.setZoomFactor(1)
  })
  contents.on('before-input-event', (event, input) => {
    if (input.type !== 'keyDown' || !(input.control || input.meta)) return
    if (ZOOM_SHORTCUT_KEYS.has(input.key)) event.preventDefault()
  })
}

/** Keep an existing window inside the work area after display changes or a move. */
function refitMainWindowToDisplay(): void {
  if (!mainWindow) return
  const bounds = mainWindow.getBounds()
  const display = screen.getDisplayMatching(bounds)
  if (boundsFitWorkArea(bounds, display.workArea)) return
  mainWindow.setBounds(clampWindowBounds(bounds, display.workArea))
}

function createWindow() {
  const sourceIcon = sourceWindowIcon()
  const bounds = centeredWindowBounds(screen.getPrimaryDisplay().workArea)
  mainWindow = new BrowserWindow({
    ...bounds,
    minWidth: Math.min(MIN_WINDOW_WIDTH, bounds.width),
    minHeight: Math.min(MIN_WINDOW_HEIGHT, bounds.height),
    maxWidth: PREFERRED_WINDOW_WIDTH,
    maxHeight: PREFERRED_WINDOW_HEIGHT,
    resizable: false,
    maximizable: false,
    fullscreenable: false,
    autoHideMenuBar: true,
    title: 'HOMEPOT Agent',
    ...(sourceIcon ? { icon: sourceIcon } : {}),
    // The window is created hidden and revealed in ready-to-show. When the app
    // was launched by the login item (wasOpenedAtLogin) it is left in the tray
    // until the operator opens it — macOS 13+ ignores the deprecated
    // openAsHidden login-item flag, so the app owns the hide-at-login behaviour.
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      zoomFactor: 1,
    },
  })
  lockWindowZoom(mainWindow)

  if (process.env.VITE_DEV_SERVER_URL) {
    mainWindow.loadURL(process.env.VITE_DEV_SERVER_URL)
    mainWindow.webContents.openDevTools({ mode: 'detach' })
  } else {
    mainWindow.loadFile(path.join(__dirname, '../dist/index.html'))
  }

  mainWindow.once('ready-to-show', () => {
    if (!hiddenLoginLaunch) {
      mainWindow?.show()
    }
  })

  mainWindow.webContents.on('did-finish-load', () => {
    mainWindow?.webContents.setZoomFactor(1)
    recordAppEvent('info', 'application', 'User interface ready')
  })
  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    recordAppEvent('error', 'application', `User interface stopped unexpectedly (${details.reason})`)
  })

  mainWindow.on('close', (event) => {
    if (tray && !isQuitting) {
      event.preventDefault()
      mainWindow?.hide()
    }
  })

  // Opening the window is a natural moment to refresh the update state. The
  // throttle keeps repeated focus changes from hammering the feed.
  mainWindow.on('focus', () => {
    maybeRunAutoUpdateCheck(UPDATE_FOCUS_MIN_GAP_MS)
  })
  mainWindow.on('move', refitMainWindowToDisplay)
}

function showMainWindow(): void {
  mainWindow?.show()
  mainWindow?.focus()
}

function openSettingsFromTray(): void {
  showMainWindow()
  mainWindow?.webContents.send('app:navigate', '/settings')
}

function buildTrayMenu(): Menu {
  const items: Electron.MenuItemConstructorOptions[] = [
    { label: 'Show', click: showMainWindow },
  ]
  const availableUpdateVersion = getAvailableUpdateVersion()
  if (availableUpdateVersion) {
    items.push(
      { type: 'separator' },
      {
        label: `Update v${availableUpdateVersion} available`,
        click: openSettingsFromTray,
      },
    )
  }
  items.push(
    { type: 'separator' },
    {
      label: 'Quit',
      click: () => {
        tray?.destroy()
        tray = null
        app.quit()
      },
    },
  )
  return Menu.buildFromTemplate(items)
}

function trayTooltip(version: string | null): string {
  return version ? `HOMEPOT Agent - Update v${version} available` : 'HOMEPOT Agent'
}

function trayTitle(version: string | null): string {
  // A short title is visible next to the icon in the macOS menu bar.
  return version ? 'Update' : ''
}

function updateTrayIndicator(version: string | null): void {
  if (!tray) return
  tray.setToolTip(trayTooltip(version))
  tray.setContextMenu(buildTrayMenu())
  if (process.platform === 'darwin') {
    tray.setTitle(trayTitle(version))
  }
}

function updateWindowOverlay(version: string | null): void {
  if (!mainWindow) return
  if (version) {
    const overlay = nativeImage
      .createFromPath(getAssetPath('electron', 'tray-icon.png'))
      .resize({ width: 16, height: 16 })
    mainWindow.setOverlayIcon(overlay, `Update v${version} available`)
  } else {
    mainWindow.setOverlayIcon(null, '')
  }
}

function updateDockBadge(version: string | null): void {
  app.dock?.setBadge(version ? '1' : '')
}

function updateDockOrWindowIndicator(version: string | null): void {
  if (process.platform === 'darwin') {
    updateDockBadge(version)
    return
  }
  if (process.platform === 'win32') {
    updateWindowOverlay(version)
  }
}

/** Reflect update availability in the tray, dock badge, and taskbar overlay. */
function refreshUpdateIndicators(): void {
  const version = getAvailableUpdateVersion()
  const key = version ?? 'none'
  if (key === trayIndicatorKey) return
  trayIndicatorKey = key
  updateTrayIndicator(version)
  updateDockOrWindowIndicator(version)
}

function createTray() {
  const iconPath = getAssetPath('electron', 'tray-icon.png')
  let icon: Electron.NativeImage
  try {
    icon = nativeImage.createFromPath(iconPath)
  } catch {
    icon = nativeImage.createEmpty()
  }

  tray = new Tray(icon)
  tray.setToolTip('HOMEPOT Agent')
  tray.setContextMenu(buildTrayMenu())
  tray.on('click', showMainWindow)

  // A state may already be known if the tray is recreated after a check.
  trayIndicatorKey = ''
  refreshUpdateIndicators()
}

function notifyDeviceUnpaired(): void {
  mainWindow?.webContents.send('device:unpaired')
}

async function prepareAndQuitAndInstall(): Promise<void> {
  // Suppress remote-unpair detection while we intentionally stop the service.
  markServiceUpdateInProgress()
  // Stop the boot-time service first so its binary is not locked when the
  // installer runs (otherwise NSIS prompts "HOMEPOT Agent cannot be closed").
  await stopAgentServiceForUpdate()
  // In child mode, stop the agent process we own so it releases its files.
  killAgent()
  quitAndInstallUpdate()
}

async function resumeDeviceProcessesAfterUpdateFailure(): Promise<void> {
  clearServiceUpdateInProgress()
  recordAppEvent('info', 'agent', 'Resuming device processes after failed update')
  if (agentServiceInstalled()) {
    const result = await ensureAgentService()
    if (result.installed) return
    recordAppEvent(
      'warning',
      'agent',
      `Could not restart the agent service after failed update: ${result.reason || 'unknown error'}`,
    )
  }
  resetAgentCrashLoop()
  startAgentProcess()
}

configureUpdater({
  refreshUpdateIndicators,
  prepareAndQuitAndInstall,
  stopDeviceProcessesForUpdate: () => {
    killEmulator()
    killAgent()
  },
  resumeAfterFailedInstall: resumeDeviceProcessesAfterUpdateFailure,
})
configureAgentService({
  writeAgentConfig,
  notifyDeviceUnpaired,
  resumeChildAgent: () => {
    resetAgentCrashLoop()
    startAgentProcess()
  },
})
configureAgentRuntime({ notifyDeviceUnpaired })

function syncLinuxAutostartOnStartup(): void {
  if (!linuxAutostartSupported()) return
  const sync = syncLinuxAutostartExecutable(linuxAutostartEnv())
  if (sync.error) {
    recordAppEvent('warning', 'settings', `Failed to refresh Linux autostart entry: ${sync.error}`)
  } else if (sync.updated) {
    recordAppEvent('info', 'settings', 'Updated Linux autostart entry for the current executable')
  }
}

function syncMacLaunchAgentOnStartup(): void {
  if (!macLaunchAgentSupported()) return
  const sync = syncMacLaunchAgentExecutable(macLaunchAgentEnv())
  if (sync.error) {
    recordAppEvent('warning', 'settings', `Failed to refresh macOS LaunchAgent: ${sync.error}`)
  } else if (sync.updated) {
    recordAppEvent('info', 'settings', 'Updated macOS LaunchAgent for the current executable')
  }
}

function migrateMacLoginItemOnStartup(): void {
  if (!macLaunchAgentSupported()) return
  if (legacyMacLoginItemEnabled() !== true) return
  const env = macLaunchAgentEnv()
  if (!isMacLaunchAgentEnabled(env)) {
    const result = setMacLaunchAgent(true, env)
    if (!result.ok) {
      recordAppEvent(
        'warning',
        'settings',
        `Failed to migrate macOS login item to LaunchAgent: ${result.error ?? 'unknown error'}`,
      )
      return
    }
    recordAppEvent('info', 'settings', 'Migrated macOS start-at-login from login item to LaunchAgent')
  }
  clearLegacyMacLoginItem()
}

function configurePlatformStartup(): void {
  if (process.platform === 'win32') {
    app.setAppUserModelId('com.homepot.agent')
  }
  applySourceAppIcon()
  syncLinuxAutostartOnStartup()
  syncMacLaunchAgentOnStartup()
  migrateMacLoginItemOnStartup()
}

function ensureDefaultLaunchAtLogin(): void {
  const isFirstLaunch = !fs.existsSync(getAppLogFile())
  if (isFirstLaunch) {
    recordAppEvent('info', 'installation', 'Installation completed; HOMEPOT Agent launched for the first time')
  }
  // Packaged installs default to Start at login enabled unless the operator
  // explicitly turned it off in Settings. Respect an explicit opt-out, and
  // enable it for fresh installs, upgrades, and repaired macOS LaunchAgents.
  // Source/dev checkouts are left untouched so the raw electron binary is
  // never registered as a login item.
  if (!app.isPackaged) return
  if (readLaunchAtLoginPreference() === false) return
  // A desktop environment can disable the XDG autostart entry without deleting
  // it (Hidden=true or X-GNOME-Autostart-enabled=false). That is the user's
  // opt-out, so do not overwrite it by auto-enabling again on every launch.
  if (process.platform === 'linux' && linuxAutostartEntryExists(linuxAutostartEnv())) return
  if (isLaunchAtLoginEnabled()) return
  if (setLaunchAtLogin(true)) {
    recordAppEvent('info', 'settings', 'Launch at login enabled automatically for the packaged install')
  } else {
    recordAppEvent('warning', 'settings', 'Could not enable launch at login by default')
  }
}

function hiddenLoginLaunchEnabled(): boolean {
  // macOS login items launch hidden via wasOpenedAtLogin; the LaunchAgent (and
  // Linux XDG autostart) pass --hidden so the same tray-first startup applies.
  if (process.argv.includes('--hidden')) return true
  if (process.platform === 'darwin') {
    return app.getLoginItemSettings().wasOpenedAtLogin
  }
  return false
}


// On macOS, remove the quarantine flag from the running app bundle so that
// Gatekeeper does not block relaunch after an in-app update. This mirrors the
// silent install experience on Windows.
async function removeMacQuarantineOnStartup(): Promise<void> {
  if (process.platform !== 'darwin' || !app.isPackaged) return
  try {
    const { execFile } = await import('node:child_process')
    const { promisify } = await import('node:util')
    const execFileAsync = promisify(execFile)
    // The app bundle is the parent of Contents/MacOS/<exe>
    const appBundle = path.resolve(process.execPath, '..', '..', '..')
    await execFileAsync('xattr', ['-dr', 'com.apple.quarantine', appBundle])
  } catch {
    // Attribute may be absent; ignore.
  }
}

function onAppReady(): void {
  if (!hasSingleInstanceLock) return
  configurePlatformStartup()
  void removeMacQuarantineOnStartup()
  configureApplicationMenu()
  ensureDefaultLaunchAtLogin()
  recordAppEvent('info', 'application', `HOMEPOT Agent ${app.getVersion()} started`)
  hiddenLoginLaunch = hiddenLoginLaunchEnabled()
  registerIpcHandlers({
    linuxAutostartEnv,
    linuxAutostartSupported,
    isLinuxAutostartEnabled,
    macLaunchAgentEnv,
    macLaunchAgentSupported,
    isMacLaunchAgentEnabled,
    desktopLoginItemOptions,
    setLaunchAtLogin,
    recordLaunchAtLoginPreference: persistLaunchAtLoginPreference,
  })
  adoptExistingEmulatorDevice()
  resumePersistedEmulator()
  migrateAgentConfigToMachineRoot()
  // Async because the service install (Windows) must finish before the app
  // decides between the service and the child-process model.
  void startDeviceAgentIfProvisioned()
  startAgentHangWatcher()
  startResilienceWatchers()
  createWindow()
  screen.on('display-metrics-changed', refitMainWindowToDisplay)
  screen.on('display-removed', refitMainWindowToDisplay)
  createTray()
  // Repair a stale elevation task in the background so a UAC prompt never
  // blocks the window from appearing.
  void repairStaleElevationOnStartup()

  scheduleAutoUpdateChecks()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow()
    } else if (mainWindow) {
      // The window can exist but stay hidden after a login-item or tray launch;
      // a dock click is the operator asking for it back on screen.
      mainWindow.show()
      mainWindow.focus()
    }
  })
}

app.whenReady().then(onAppReady)

app.on('before-quit', () => {
  isQuitting = true
  recordAppEvent('info', 'application', 'HOMEPOT Agent is stopping')
  stopNetworkWatcher?.()
  stopNetworkWatcher = null
  killEmulator()
  killAgent()
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit()
  }
})
