import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import path from 'node:path'

interface FakeWindow {
  options: Record<string, unknown>
  bounds: { x: number; y: number; width: number; height: number }
  once: ReturnType<typeof vi.fn>
  on: ReturnType<typeof vi.fn>
  show: ReturnType<typeof vi.fn>
  focus: ReturnType<typeof vi.fn>
  hide: ReturnType<typeof vi.fn>
  loadURL: ReturnType<typeof vi.fn>
  loadFile: ReturnType<typeof vi.fn>
  setOverlayIcon: ReturnType<typeof vi.fn>
  getBounds: ReturnType<typeof vi.fn>
  setBounds: ReturnType<typeof vi.fn>
  webContents: {
    openDevTools: ReturnType<typeof vi.fn>
    send: ReturnType<typeof vi.fn>
    on: ReturnType<typeof vi.fn>
    setVisualZoomLevelLimits: ReturnType<typeof vi.fn>
    setZoomFactor: ReturnType<typeof vi.fn>
  }
  handlers: Record<string, (...args: unknown[]) => void>
  onceHandlers: Record<string, () => void>
  webHandlers: Record<string, (...args: unknown[]) => void>
}

interface FakeTray {
  icon: unknown
  setToolTip: ReturnType<typeof vi.fn>
  setContextMenu: ReturnType<typeof vi.fn>
  setTitle: ReturnType<typeof vi.fn>
  on: ReturnType<typeof vi.fn>
  destroy: ReturnType<typeof vi.fn>
  handlers: Record<string, (...args: unknown[]) => void>
}

const mocks = vi.hoisted(() => {
  const appHandlers: Record<string, (...args: unknown[]) => void> = {}
  const nativeUpdaterHandlers: Record<string, (...args: unknown[]) => void> = {}
  const powerHandlers: Record<string, () => void> = {}
  const screenHandlers: Record<string, (...args: unknown[]) => void> = {}
  const powerMonitor = {
    on: vi.fn((event: string, handler: () => void) => {
      powerHandlers[event] = handler
    }),
  }
  const app = {
    requestSingleInstanceLock: vi.fn(() => true),
    quit: vi.fn(),
    on: vi.fn((event: string, handler: (...args: unknown[]) => void) => {
      appHandlers[event] = handler
    }),
    whenReady: vi.fn(() => {
      return {
        then: (callback: () => void) => {
          mocks.readyCallback = callback
        },
      }
    }),
    isPackaged: true,
    getAppPath: vi.fn(() => '/app'),
    setLoginItemSettings: vi.fn(),
    getLoginItemSettings: vi.fn(
      (): { wasOpenedAtLogin?: boolean; openAtLogin?: boolean } => ({ wasOpenedAtLogin: false }),
    ),
    getVersion: vi.fn(() => '0.3.66'),
    setAppUserModelId: vi.fn(),
    dock: { setBadge: vi.fn() } as { setBadge: (badge: string) => void } | null,
  }
  return {
    appHandlers,
    nativeUpdaterHandlers,
    powerHandlers,
    screenHandlers,
    powerMonitor,
    screen: {
      getPrimaryDisplay: vi.fn(() => ({
        workArea: { x: 0, y: 0, width: 1440, height: 900 },
      })),
      getDisplayMatching: vi.fn(() => ({
        workArea: { x: 0, y: 0, width: 1440, height: 900 },
      })),
      on: vi.fn((event: string, handler: (...args: unknown[]) => void) => {
        screenHandlers[event] = handler
      }),
    },
    nativeAutoUpdater: {
      on: vi.fn((event: string, handler: (...args: unknown[]) => void) => {
        nativeUpdaterHandlers[event] = handler
      }),
    },
    readyCallback: undefined as (() => void) | undefined,
    app,
    fs: { existsSync: vi.fn() },
    getAppLogFile: vi.fn(() => '/logs/app-events.json'),
    recordAppEvent: vi.fn(),
    applySourceAppIcon: vi.fn(),
    getAssetPath: vi.fn((...segments: string[]) => path.join('/assets', ...segments)),
    getSourceResourcePath: vi.fn(() => '/source/resources/icon.png'),
    configureAgentService: vi.fn(),
    markServiceUpdateInProgress: vi.fn(),
    clearServiceUpdateInProgress: vi.fn(),
    stopAgentServiceForUpdate: vi.fn(async () => {}),
    agentServiceInstalled: vi.fn(() => true),
    ensureAgentService: vi.fn(
      async (): Promise<{ installed: boolean; reason: string | null }> => ({
        installed: true,
        reason: null,
      }),
    ),
    configureAgentRuntime: vi.fn(),
    handleSystemResume: vi.fn(),
    handleSystemSuspend: vi.fn(),
    killAgent: vi.fn(),
    migrateAgentConfigToMachineRoot: vi.fn(),
    resetAgentCrashLoop: vi.fn(),
    startAgentHangWatcher: vi.fn(),
    startAgentProcess: vi.fn(),
    startDeviceAgentIfProvisioned: vi.fn(async () => {}),
    wakeAgent: vi.fn(),
    writeAgentConfig: vi.fn(() => '/config.json'),
    startNetworkChangeWatcher: vi.fn((onChange: (next: string, previous: string) => void) => {
      mocks.networkOnChange = onChange
      return mocks.stopNetworkWatcher
    }),
    networkOnChange: null as ((next: string, previous: string) => void) | null,
    stopNetworkWatcher: vi.fn(),
    adoptExistingEmulatorDevice: vi.fn(),
    killEmulator: vi.fn(),
    resumePersistedEmulator: vi.fn(),
    registerIpcHandlers: vi.fn(),
    isLinuxAutostartEnabled: vi.fn(() => true),
    linuxAutostartEntryExists: vi.fn(() => false),
    setLinuxAutostart: vi.fn(),
    syncLinuxAutostartExecutable: vi.fn((): { updated?: boolean; error?: string } => ({
      updated: false,
    })),
    isMacLaunchAgentEnabled: vi.fn(() => true),
    setMacLaunchAgent: vi.fn((): { ok: boolean; enabled: boolean; path: string; error?: string } => ({
      ok: true,
      enabled: true,
      path: '/plist',
    })),
    syncMacLaunchAgentExecutable: vi.fn((): { updated?: boolean; error?: string } => ({
      updated: false,
    })),
    readLaunchAtLoginPreference: vi.fn((): boolean | null => null),
    writeLaunchAtLoginPreference: vi.fn((): { ok: boolean; path: string; error?: string } => ({
      ok: true,
      path: '/preference',
    })),
    repairStaleElevationOnStartup: vi.fn(async () => {}),
    configureUpdater: vi.fn(),
    getAvailableUpdateVersion: vi.fn((): string | null => null),
    maybeRunAutoUpdateCheck: vi.fn(),
    quitAndInstallUpdate: vi.fn(),
    scheduleAutoUpdateChecks: vi.fn(),
    nativeImage: {
      createFromPath: vi.fn(),
      createEmpty: vi.fn(() => ({ empty: true })),
    },
    windows: [] as FakeWindow[],
    nextWindows: [] as FakeWindow[] | null,
    createWindowObject: (options: Record<string, unknown>): FakeWindow => {
      const handlers: Record<string, (...args: unknown[]) => void> = {}
      const onceHandlers: Record<string, () => void> = {}
      const webHandlers: Record<string, (...args: unknown[]) => void> = {}
      const win: FakeWindow = {
        options,
        bounds: {
          x: typeof options.x === 'number' ? options.x : 0,
          y: typeof options.y === 'number' ? options.y : 0,
          width: typeof options.width === 'number' ? options.width : 0,
          height: typeof options.height === 'number' ? options.height : 0,
        },
        once: vi.fn((event: string, callback: () => void) => {
          onceHandlers[event] = callback
        }),
        on: vi.fn((event: string, callback: (...args: unknown[]) => void) => {
          handlers[event] = callback
        }),
        show: vi.fn(),
        focus: vi.fn(),
        hide: vi.fn(),
        loadURL: vi.fn(),
        loadFile: vi.fn(),
        setOverlayIcon: vi.fn(),
        getBounds: vi.fn(() => win.bounds),
        setBounds: vi.fn((next: Partial<FakeWindow['bounds']>) => {
          win.bounds = { ...win.bounds, ...next }
        }),
        webContents: {
          openDevTools: vi.fn(),
          send: vi.fn(),
          on: vi.fn((event: string, callback: (...args: unknown[]) => void) => {
            webHandlers[event] = callback
          }),
          setVisualZoomLevelLimits: vi.fn(() => Promise.resolve()),
          setZoomFactor: vi.fn(),
        },
        handlers,
        onceHandlers,
        webHandlers,
      }
      mocks.windows.push(win)
      return win
    },
    tray: null as FakeTray | null,
    menuTemplates: [] as unknown[][],
    createTrayObject: (icon: unknown): FakeTray => {
      const handlers: Record<string, (...args: unknown[]) => void> = {}
      const tray: FakeTray = {
        icon,
        setToolTip: vi.fn(),
        setContextMenu: vi.fn(),
        setTitle: vi.fn(),
        on: vi.fn((event: string, callback: (...args: unknown[]) => void) => {
          handlers[event] = callback
        }),
        destroy: vi.fn(),
        handlers,
      }
      mocks.tray = tray
      return tray
    },
  }
})

vi.mock('electron', () => ({
  app: mocks.app,
  autoUpdater: mocks.nativeAutoUpdater,
  powerMonitor: mocks.powerMonitor,
  screen: mocks.screen,
  BrowserWindow: class {
    constructor(options: Record<string, unknown>) {
      return mocks.createWindowObject(options)
    }
    static getAllWindows() {
      return mocks.nextWindows ?? mocks.windows
    }
  },
  Tray: class {
    constructor(icon: unknown) {
      return mocks.createTrayObject(icon)
    }
  },
  Menu: {
    buildFromTemplate: vi.fn((template: unknown[]) => {
      mocks.menuTemplates.push(template)
      return { template: template }
    }),
    setApplicationMenu: vi.fn(),
  },
  nativeImage: mocks.nativeImage,
}))

vi.mock('node:fs', () => ({ default: mocks.fs }))

vi.mock('../../electron/appLog', () => ({
  getAppLogFile: mocks.getAppLogFile,
  recordAppEvent: mocks.recordAppEvent,
}))

vi.mock('../../electron/appPaths', () => ({
  applySourceAppIcon: mocks.applySourceAppIcon,
  getAssetPath: mocks.getAssetPath,
  getSourceResourcePath: mocks.getSourceResourcePath,
}))

vi.mock('../../electron/agentService', () => ({
  configureAgentService: mocks.configureAgentService,
  markServiceUpdateInProgress: mocks.markServiceUpdateInProgress,
  clearServiceUpdateInProgress: mocks.clearServiceUpdateInProgress,
  stopAgentServiceForUpdate: mocks.stopAgentServiceForUpdate,
  agentServiceInstalled: mocks.agentServiceInstalled,
  ensureAgentService: mocks.ensureAgentService,
}))

vi.mock('../../electron/agentRuntime', () => ({
  configureAgentRuntime: mocks.configureAgentRuntime,
  handleSystemResume: mocks.handleSystemResume,
  handleSystemSuspend: mocks.handleSystemSuspend,
  killAgent: mocks.killAgent,
  migrateAgentConfigToMachineRoot: mocks.migrateAgentConfigToMachineRoot,
  resetAgentCrashLoop: mocks.resetAgentCrashLoop,
  startAgentHangWatcher: mocks.startAgentHangWatcher,
  startAgentProcess: mocks.startAgentProcess,
  startDeviceAgentIfProvisioned: mocks.startDeviceAgentIfProvisioned,
  wakeAgent: mocks.wakeAgent,
  writeAgentConfig: mocks.writeAgentConfig,
}))

vi.mock('../../electron/networkMonitor', () => ({
  startNetworkChangeWatcher: mocks.startNetworkChangeWatcher,
}))

vi.mock('../../electron/emulator', () => ({
  adoptExistingEmulatorDevice: mocks.adoptExistingEmulatorDevice,
  killEmulator: mocks.killEmulator,
  resumePersistedEmulator: mocks.resumePersistedEmulator,
}))

vi.mock('../../electron/ipcHandlers', () => ({
  registerIpcHandlers: mocks.registerIpcHandlers,
}))

vi.mock('../../electron/launchAtLogin', () => ({
  isLinuxAutostartEnabled: mocks.isLinuxAutostartEnabled,
  isMacLaunchAgentEnabled: mocks.isMacLaunchAgentEnabled,
  linuxAutostartEntryExists: mocks.linuxAutostartEntryExists,
  readLaunchAtLoginPreference: mocks.readLaunchAtLoginPreference,
  setLinuxAutostart: mocks.setLinuxAutostart,
  setMacLaunchAgent: mocks.setMacLaunchAgent,
  syncLinuxAutostartExecutable: mocks.syncLinuxAutostartExecutable,
  syncMacLaunchAgentExecutable: mocks.syncMacLaunchAgentExecutable,
  writeLaunchAtLoginPreference: mocks.writeLaunchAtLoginPreference,
}))

vi.mock('../../electron/managedElevation', () => ({
  repairStaleElevationOnStartup: mocks.repairStaleElevationOnStartup,
}))

vi.mock('../../electron/updater', () => ({
  configureUpdater: mocks.configureUpdater,
  getAvailableUpdateVersion: mocks.getAvailableUpdateVersion,
  maybeRunAutoUpdateCheck: mocks.maybeRunAutoUpdateCheck,
  quitAndInstallUpdate: mocks.quitAndInstallUpdate,
  scheduleAutoUpdateChecks: mocks.scheduleAutoUpdateChecks,
  UPDATE_FOCUS_MIN_GAP_MS: 120000,
}))

const originalPlatform = process.platform
const originalArgv = process.argv

function setPlatform(platform: NodeJS.Platform): void {
  Object.defineProperty(process, 'platform', { value: platform, configurable: true })
}

async function importMain(): Promise<void> {
  vi.resetModules()
  await import('../../electron/main')
}

async function flushPromises(rounds = 20): Promise<void> {
  for (let index = 0; index < rounds; index += 1) await Promise.resolve()
}

beforeEach(() => {
  vi.clearAllMocks()
  for (const key of Object.keys(mocks.appHandlers)) delete mocks.appHandlers[key]
  for (const key of Object.keys(mocks.nativeUpdaterHandlers)) delete mocks.nativeUpdaterHandlers[key]
  for (const key of Object.keys(mocks.powerHandlers)) delete mocks.powerHandlers[key]
  for (const key of Object.keys(mocks.screenHandlers)) delete mocks.screenHandlers[key]
  mocks.screen.getPrimaryDisplay.mockReturnValue({
    workArea: { x: 0, y: 0, width: 1440, height: 900 },
  })
  mocks.screen.getDisplayMatching.mockReturnValue({
    workArea: { x: 0, y: 0, width: 1440, height: 900 },
  })
  mocks.nativeAutoUpdater.on.mockClear()
  mocks.networkOnChange = null
  mocks.readyCallback = undefined
  mocks.windows = []
  mocks.nextWindows = null
  mocks.tray = null
  mocks.menuTemplates = []
  mocks.app.requestSingleInstanceLock.mockReturnValue(true)
  mocks.app.isPackaged = true
  mocks.app.getAppPath.mockReturnValue('/app')
  mocks.app.getLoginItemSettings.mockReturnValue({ wasOpenedAtLogin: false })
  mocks.app.dock = { setBadge: vi.fn() }
  mocks.fs.existsSync.mockReturnValue(true)
  mocks.getAvailableUpdateVersion.mockReturnValue(null)
  mocks.getSourceResourcePath.mockReturnValue('/source/resources/icon.png')
  mocks.isLinuxAutostartEnabled.mockReturnValue(true)
  mocks.linuxAutostartEntryExists.mockReturnValue(false)
  mocks.setLinuxAutostart.mockReturnValue({ ok: true })
  mocks.syncLinuxAutostartExecutable.mockReturnValue({ updated: false })
  mocks.setMacLaunchAgent.mockReturnValue({ ok: true, enabled: true, path: '/plist' })
  mocks.syncMacLaunchAgentExecutable.mockReturnValue({ updated: false })
  mocks.readLaunchAtLoginPreference.mockReturnValue(null)
  mocks.writeLaunchAtLoginPreference.mockReturnValue({ ok: true, path: '/preference' })
  mocks.nativeImage.createFromPath.mockReturnValue({ resize: vi.fn(() => ({ resized: true })) })
  mocks.nativeImage.createEmpty.mockReturnValue({ empty: true })
  setPlatform(originalPlatform)
  process.argv = originalArgv
  vi.stubEnv('VITE_DEV_SERVER_URL', '')
})

afterEach(() => {
  setPlatform(originalPlatform)
  process.argv = originalArgv
  vi.unstubAllEnvs()
})

describe('electron main startup', () => {
  it('wires app ready startup, window, tray, menu actions, and app events', async () => {
    setPlatform('darwin')
    mocks.app.getLoginItemSettings.mockReturnValue({ wasOpenedAtLogin: false })
    await importMain()
    expect(mocks.configureUpdater).toHaveBeenCalledTimes(1)
    expect(mocks.configureAgentService).toHaveBeenCalledTimes(1)
    expect(mocks.configureAgentRuntime).toHaveBeenCalledTimes(1)
    expect(mocks.readyCallback).toBeTypeOf('function')

    mocks.readyCallback!()
    expect(mocks.applySourceAppIcon).toHaveBeenCalledTimes(1)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'application',
      'HOMEPOT Agent 0.3.66 started',
    )
    expect(mocks.registerIpcHandlers).toHaveBeenCalledWith(
      expect.objectContaining({
        linuxAutostartEnv: expect.any(Function),
        linuxAutostartSupported: expect.any(Function),
        isLinuxAutostartEnabled: expect.any(Function),
        setLaunchAtLogin: expect.any(Function),
      }),
    )
    expect(mocks.adoptExistingEmulatorDevice).toHaveBeenCalled()
    expect(mocks.resumePersistedEmulator).toHaveBeenCalled()
    expect(mocks.migrateAgentConfigToMachineRoot).toHaveBeenCalled()
    expect(mocks.startDeviceAgentIfProvisioned).toHaveBeenCalled()
    expect(mocks.startAgentHangWatcher).toHaveBeenCalled()
    expect(mocks.startNetworkChangeWatcher).toHaveBeenCalled()
    expect(mocks.powerHandlers['suspend']).toBeTypeOf('function')
    expect(mocks.powerHandlers['resume']).toBeTypeOf('function')
    expect(mocks.powerHandlers['unlock-screen']).toBeTypeOf('function')
    mocks.powerHandlers['suspend']!()
    expect(mocks.handleSystemSuspend).toHaveBeenCalled()
    mocks.powerHandlers['resume']!()
    expect(mocks.handleSystemResume).toHaveBeenCalled()
    mocks.powerHandlers['unlock-screen']!()
    expect(mocks.wakeAgent).toHaveBeenCalledWith('unlock-screen')
    mocks.networkOnChange!('next', 'previous')
    expect(mocks.wakeAgent).toHaveBeenCalledWith('network-change')
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'agent',
      'Network interface changed; waking device agent',
    )
    expect(mocks.repairStaleElevationOnStartup).toHaveBeenCalled()
    expect(mocks.scheduleAutoUpdateChecks).toHaveBeenCalled()

    const window = mocks.windows[0]
    expect(window.options).toMatchObject({
      title: 'HOMEPOT Agent',
      show: false,
    })
    expect(window.loadFile).toHaveBeenCalledWith(expect.stringMatching(/dist[/\\]index\.html$/))
    expect(window.once).toHaveBeenCalledWith('ready-to-show', expect.any(Function))
    expect(mocks.tray).toBeTruthy()
    expect(mocks.tray!.setToolTip).toHaveBeenCalledWith('HOMEPOT Agent')
    expect(mocks.tray!.on).toHaveBeenCalledWith('click', expect.any(Function))

    window.onceHandlers['ready-to-show']!()
    expect(window.show).toHaveBeenCalledTimes(1)
    window.webHandlers['did-finish-load']!()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith('info', 'application', 'User interface ready')
    window.webHandlers['render-process-gone']!({}, { reason: 'crashed' })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'application',
      'User interface stopped unexpectedly (crashed)',
    )

    const closeEvent = { preventDefault: vi.fn() }
    window.handlers.close!(closeEvent)
    expect(closeEvent.preventDefault).toHaveBeenCalled()
    expect(window.hide).toHaveBeenCalled()

    // The native updater's quitAndInstall closes windows before before-quit;
    // before-quit-for-update must let the close through so the install starts.
    const updaterCloseEvent = { preventDefault: vi.fn() }
    mocks.nativeUpdaterHandlers['before-quit-for-update']!()
    window.handlers.close!(updaterCloseEvent)
    expect(updaterCloseEvent.preventDefault).not.toHaveBeenCalled()

    window.handlers.focus!()
    expect(mocks.maybeRunAutoUpdateCheck).toHaveBeenCalledWith(120000)

    const trayTemplate = mocks.menuTemplates.at(-1) as Array<Record<string, unknown>>
    const quitItem = trayTemplate.find((item) => item.label === 'Quit')
    ;(quitItem!.click as () => void)()
    expect(mocks.tray!.destroy).toHaveBeenCalled()
    expect(mocks.app.quit).toHaveBeenCalled()

    const activateHandler = mocks.appHandlers['activate']
    mocks.nextWindows = []
    activateHandler!()
    expect(mocks.windows).toHaveLength(2)
    mocks.nextWindows = null
    const currentWindow = mocks.windows[1]
    activateHandler!()
    expect(currentWindow.show).toHaveBeenCalled()
    expect(currentWindow.focus).toHaveBeenCalled()

    mocks.appHandlers['second-instance']!()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'application',
      'Another launch was redirected to the running application',
    )
    mocks.appHandlers['before-quit']!()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'application',
      'HOMEPOT Agent is stopping',
    )
    expect(mocks.stopNetworkWatcher).toHaveBeenCalled()
    expect(mocks.killEmulator).toHaveBeenCalled()
    expect(mocks.killAgent).toHaveBeenCalled()

    mocks.app.quit.mockClear()
    mocks.appHandlers['window-all-closed']!()
    expect(mocks.app.quit).not.toHaveBeenCalled()
    setPlatform('win32')
    mocks.appHandlers['window-all-closed']!()
    expect(mocks.app.quit).toHaveBeenCalledTimes(1)
  })

  it('centres the preferred window frame inside the primary display work area', async () => {
    setPlatform('darwin')
    await importMain()
    mocks.readyCallback!()

    const window = mocks.windows[0]
    expect(window.options).toMatchObject({
      width: 420,
      height: 740,
      x: 510,
      y: 80,
      minWidth: 320,
      minHeight: 480,
      maxWidth: 420,
      maxHeight: 740,
      resizable: false,
      maximizable: false,
      fullscreenable: false,
      autoHideMenuBar: true,
      webPreferences: expect.objectContaining({ zoomFactor: 1 }),
    })
  })

  it('removes default zoom and fullscreen menu roles while keeping standard macOS menus', async () => {
    setPlatform('darwin')
    await importMain()
    mocks.readyCallback!()
    const appMenu = mocks.menuTemplates[0] as Array<Record<string, unknown>>
    expect(appMenu.map((item) => item.role ?? item.label)).toEqual([
      'appMenu',
      'editMenu',
      'Window',
    ])
    expect(JSON.stringify(appMenu)).not.toContain('zoom')
    expect(JSON.stringify(appMenu)).not.toContain('togglefullscreen')

    vi.clearAllMocks()
    setPlatform('win32')
    await importMain()
    mocks.readyCallback!()
    expect((await import('electron')).Menu.setApplicationMenu).toHaveBeenCalledWith(null)
  })

  it('clamps the window to a smaller or scaled display work area', async () => {
    setPlatform('win32')
    mocks.screen.getPrimaryDisplay.mockReturnValue({
      workArea: { x: 100, y: 50, width: 800, height: 560 },
    })
    await importMain()
    mocks.readyCallback!()

    expect(mocks.windows[0].options).toMatchObject({
      width: 420,
      height: 528,
      x: 290,
      y: 66,
      minWidth: 320,
      minHeight: 480,
      maxWidth: 420,
      maxHeight: 740,
    })

    mocks.windows.length = 0
    mocks.screen.getPrimaryDisplay.mockReturnValue({
      workArea: { x: 0, y: 0, width: 300, height: 400 },
    })
    await importMain()
    mocks.readyCallback!()
    expect(mocks.windows[0].options).toMatchObject({
      width: 268,
      height: 368,
      x: 16,
      y: 16,
      minWidth: 268,
      minHeight: 368,
    })
  })

  it('locks renderer zoom and blocks zoom keyboard shortcuts', async () => {
    setPlatform('win32')
    await importMain()
    mocks.readyCallback!()

    const window = mocks.windows[0]
    expect(window.webContents.setVisualZoomLevelLimits).toHaveBeenCalledWith(1, 1)
    expect(window.webContents.setZoomFactor).toHaveBeenCalledWith(1)

    window.webContents.setZoomFactor.mockClear()
    window.webHandlers['zoom-changed']!()
    expect(window.webContents.setZoomFactor).toHaveBeenCalledWith(1)

    const zoomEvent = { preventDefault: vi.fn() }
    window.webHandlers['before-input-event']!(zoomEvent, {
      type: 'keyDown',
      key: '=',
      control: true,
      meta: false,
    })
    expect(zoomEvent.preventDefault).toHaveBeenCalled()

    const copyEvent = { preventDefault: vi.fn() }
    window.webHandlers['before-input-event']!(copyEvent, {
      type: 'keyDown',
      key: 'c',
      control: true,
      meta: false,
    })
    expect(copyEvent.preventDefault).not.toHaveBeenCalled()
  })

  it('refits the window when display metrics change or it moves off its display', async () => {
    setPlatform('win32')
    await importMain()
    mocks.readyCallback!()

    const window = mocks.windows[0]
    expect(window.handlers.move).toBeTypeOf('function')
    expect(mocks.screenHandlers['display-metrics-changed']).toBeTypeOf('function')
    expect(mocks.screenHandlers['display-removed']).toBeTypeOf('function')

    mocks.screen.getDisplayMatching.mockReturnValue({
      workArea: { x: 0, y: 0, width: 800, height: 600 },
    })
    window.bounds = { x: 1000, y: 300, width: 420, height: 740 }
    mocks.screenHandlers['display-metrics-changed']!()
    expect(window.setBounds).toHaveBeenCalledWith({
      x: 380,
      y: 32,
      width: 420,
      height: 568,
    })

    window.setBounds.mockClear()
    window.handlers.move!()
    expect(window.setBounds).not.toHaveBeenCalled()

    window.bounds = { x: 900, y: 400, width: 420, height: 568 }
    window.handlers.move!()
    expect(window.setBounds).toHaveBeenCalledWith({
      x: 380,
      y: 32,
      width: 420,
      height: 568,
    })
  })

  it('migrates a legacy macOS login item to the LaunchAgent and clears the old item', async () => {
    setPlatform('darwin')
    mocks.app.isPackaged = true
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.isMacLaunchAgentEnabled.mockReturnValueOnce(false)
    mocks.app.getLoginItemSettings.mockReturnValue({
      wasOpenedAtLogin: false,
      openAtLogin: true,
    })
    await importMain()
    mocks.readyCallback!()

    expect(mocks.setMacLaunchAgent).toHaveBeenCalledWith(
      true,
      expect.objectContaining({ executablePath: process.execPath }),
    )
    expect(mocks.app.setLoginItemSettings).toHaveBeenCalledWith({ openAtLogin: false })
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'settings',
      'Migrated macOS start-at-login from login item to LaunchAgent',
    )
  })

  it('keeps the legacy login item when LaunchAgent migration fails', async () => {
    setPlatform('darwin')
    mocks.app.isPackaged = true
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.isMacLaunchAgentEnabled.mockReturnValueOnce(false)
    mocks.setMacLaunchAgent.mockReturnValueOnce({
      ok: false,
      enabled: false,
      path: '/plist',
      error: 'disk full',
    })
    mocks.app.getLoginItemSettings.mockReturnValue({
      wasOpenedAtLogin: false,
      openAtLogin: true,
    })
    await importMain()
    mocks.readyCallback!()

    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'settings',
      'Failed to migrate macOS login item to LaunchAgent: disk full',
    )
    expect(mocks.app.setLoginItemSettings).not.toHaveBeenCalled()
  })

  it('removes a stale legacy login item when the LaunchAgent is already installed', async () => {
    setPlatform('darwin')
    mocks.app.isPackaged = true
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.isMacLaunchAgentEnabled.mockReturnValue(true)
    mocks.app.getLoginItemSettings.mockReturnValue({
      wasOpenedAtLogin: false,
      openAtLogin: true,
    })
    await importMain()
    mocks.readyCallback!()

    expect(mocks.setMacLaunchAgent).not.toHaveBeenCalled()
    expect(mocks.app.setLoginItemSettings).toHaveBeenCalledWith({ openAtLogin: false })
  })

  it('clears a legacy login item when toggling macOS start at login', async () => {
    setPlatform('darwin')
    mocks.app.isPackaged = true
    mocks.fs.existsSync.mockReturnValue(true)
    await importMain()
    mocks.readyCallback!()

    const deps = mocks.registerIpcHandlers.mock.calls[0][0] as {
      setLaunchAtLogin: (openAtLogin: boolean) => boolean
    }
    mocks.setMacLaunchAgent.mockClear()
    mocks.app.setLoginItemSettings.mockClear()
    mocks.app.getLoginItemSettings.mockReturnValue({
      wasOpenedAtLogin: false,
      openAtLogin: true,
    })
    expect(deps.setLaunchAtLogin(false)).toBe(true)
    expect(mocks.setMacLaunchAgent).toHaveBeenCalledWith(
      false,
      expect.objectContaining({ executablePath: process.execPath }),
    )
    expect(mocks.app.setLoginItemSettings).toHaveBeenCalledWith({ openAtLogin: false })
  })

  it('logs legacy macOS login item read and clear failures without throwing', async () => {
    setPlatform('darwin')
    mocks.app.isPackaged = true
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.isMacLaunchAgentEnabled.mockReturnValue(true)
    await importMain()
    mocks.readyCallback!()

    const deps = mocks.registerIpcHandlers.mock.calls[0][0] as {
      setLaunchAtLogin: (openAtLogin: boolean) => boolean
    }
    mocks.app.getLoginItemSettings.mockImplementationOnce(() => {
      throw new Error('read failed')
    })
    expect(deps.setLaunchAtLogin(true)).toBe(true)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'settings',
      'Failed to read legacy macOS login item: Error: read failed',
    )

    mocks.app.getLoginItemSettings.mockReturnValue({
      wasOpenedAtLogin: false,
      openAtLogin: true,
    })
    mocks.app.setLoginItemSettings.mockImplementationOnce(() => {
      throw new Error('clear failed')
    })
    expect(deps.setLaunchAtLogin(false)).toBe(true)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'settings',
      'Failed to remove legacy macOS login item: Error: clear failed',
    )
  })

  it('uses dev server URL and source icon in development windows', async () => {
    setPlatform('win32')
    mocks.app.isPackaged = false
    vi.stubEnv('VITE_DEV_SERVER_URL', 'http://localhost:5174')
    await importMain()
    mocks.readyCallback!()
    const window = mocks.windows[0]
    expect(window.options.icon).toBe('/source/resources/icon.png')
    expect(window.loadURL).toHaveBeenCalledWith('http://localhost:5174')
    expect(window.webContents.openDevTools).toHaveBeenCalledWith({ mode: 'detach' })
    expect(mocks.app.setAppUserModelId).toHaveBeenCalledWith('com.homepot.agent')
    expect(mocks.getSourceResourcePath).toHaveBeenCalledWith('resources', 'windows', 'icon.ico')
  })

  it('enables launch at login by default for existing packaged installs', async () => {
    setPlatform('darwin')
    mocks.app.isPackaged = true
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.isMacLaunchAgentEnabled.mockReturnValueOnce(false)
    await importMain()
    mocks.readyCallback!()

    expect(mocks.setMacLaunchAgent).toHaveBeenCalledWith(
      true,
      expect.objectContaining({ executablePath: process.execPath }),
    )
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'settings',
      'Launch at login enabled automatically for the packaged install',
    )
  })

  it('respects an explicit user opt-out from Start at login', async () => {
    setPlatform('darwin')
    mocks.app.isPackaged = true
    mocks.fs.existsSync.mockReturnValue(true)
    mocks.readLaunchAtLoginPreference.mockReturnValue(false)
    mocks.isMacLaunchAgentEnabled.mockReturnValue(false)
    await importMain()
    mocks.readyCallback!()

    expect(mocks.setMacLaunchAgent).not.toHaveBeenCalled()
    expect(mocks.recordAppEvent).not.toHaveBeenCalledWith(
      'info',
      'settings',
      'Launch at login enabled automatically for the packaged install',
    )
  })

  it('resolves Windows packaged login items hidden in the tray and reads matching options', async () => {
    setPlatform('win32')
    mocks.app.isPackaged = true
    mocks.app.getLoginItemSettings.mockReturnValue({ openAtLogin: false })
    await importMain()
    mocks.readyCallback!()

    expect(mocks.app.getLoginItemSettings).toHaveBeenCalledWith({
      path: process.execPath,
      args: ['--hidden'],
    })
    expect(mocks.app.setLoginItemSettings).toHaveBeenCalledWith({
      openAtLogin: true,
      args: ['--hidden'],
    })

    const deps = mocks.registerIpcHandlers.mock.calls[0][0] as {
      desktopLoginItemOptions?: () => unknown
      setLaunchAtLogin: (openAtLogin: boolean) => boolean
    }
    expect(deps.desktopLoginItemOptions?.()).toEqual({
      path: process.execPath,
      args: ['--hidden'],
    })
    expect(deps.setLaunchAtLogin(false)).toBe(true)
    expect(mocks.app.setLoginItemSettings).toHaveBeenLastCalledWith({
      openAtLogin: false,
      args: ['--hidden'],
    })
  })

  it('does not overwrite a Linux autostart entry disabled by the desktop environment', async () => {
    setPlatform('linux')
    mocks.app.isPackaged = true
    mocks.linuxAutostartEntryExists.mockReturnValue(true)
    mocks.isLinuxAutostartEnabled.mockReturnValue(false)
    await importMain()
    mocks.readyCallback!()

    expect(mocks.setLinuxAutostart).not.toHaveBeenCalled()
    expect(mocks.recordAppEvent).not.toHaveBeenCalledWith(
      'info',
      'settings',
      'Launch at login enabled automatically for the packaged install',
    )
  })

  it('handles first launch, hidden login launch, and desktop login settings', async () => {
    setPlatform('darwin')
    mocks.app.isPackaged = true
    mocks.app.getLoginItemSettings.mockReturnValue({ wasOpenedAtLogin: true })
    mocks.fs.existsSync.mockReturnValue(false)
    mocks.isMacLaunchAgentEnabled.mockReturnValueOnce(false)
    await importMain()
    mocks.readyCallback!()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'installation',
      'Installation completed; HOMEPOT Agent launched for the first time',
    )
    expect(mocks.setMacLaunchAgent).toHaveBeenCalledWith(
      true,
      expect.objectContaining({ executablePath: process.execPath }),
    )
    expect(mocks.app.setLoginItemSettings).not.toHaveBeenCalled()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'settings',
      'Launch at login enabled automatically for the packaged install',
    )
    const window = mocks.windows[0]
    window.onceHandlers['ready-to-show']!()
    expect(window.show).not.toHaveBeenCalled()

    const deps = mocks.registerIpcHandlers.mock.calls[0][0] as {
      setLaunchAtLogin: (openAtLogin: boolean) => boolean
      linuxAutostartEnv: () => Record<string, string | undefined>
      linuxAutostartSupported: () => boolean
    }
    mocks.app.isPackaged = false
    expect(deps.setLaunchAtLogin(false)).toBe(true)
    expect(mocks.app.setLoginItemSettings).toHaveBeenLastCalledWith({
      openAtLogin: false,
      path: process.execPath,
      args: ['/app'],
    })
    expect(deps.linuxAutostartSupported()).toBe(false)
    vi.stubEnv('XDG_CONFIG_HOME', '/custom/config-home')
    vi.stubEnv('APPIMAGE', '/opt/HOMEPOT Agent/homepot-agent.AppImage')
    const env = deps.linuxAutostartEnv()
    expect(env).toEqual({
      home: expect.any(String),
      configHome: '/custom/config-home',
      executablePath: process.execPath,
      appImagePath: '/opt/HOMEPOT Agent/homepot-agent.AppImage',
    })

    mocks.app.setLoginItemSettings.mockImplementationOnce(() => {
      throw new Error('login settings failed')
    })
    expect(deps.setLaunchAtLogin(true)).toBe(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'settings',
      'Failed to update launch-at-login setting: Error: login settings failed',
    )
  })

  it('handles Linux autostart enable, sync errors, and hidden startup arguments', async () => {
    setPlatform('linux')
    process.argv = [...originalArgv, '--hidden']
    mocks.app.isPackaged = true
    mocks.syncLinuxAutostartExecutable.mockReturnValue({ error: 'bad permissions' })
    await importMain()
    mocks.readyCallback!()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'settings',
      'Failed to refresh Linux autostart entry: bad permissions',
    )
    const window = mocks.windows[0]
    window.onceHandlers['ready-to-show']!()
    expect(window.show).not.toHaveBeenCalled()

    const deps = mocks.registerIpcHandlers.mock.calls[0][0] as {
      setLaunchAtLogin: (openAtLogin: boolean) => boolean
      linuxAutostartSupported: () => boolean
    }
    expect(deps.linuxAutostartSupported()).toBe(true)
    mocks.setLinuxAutostart.mockReturnValueOnce({ ok: true })
    expect(deps.setLaunchAtLogin(true)).toBe(true)
    expect(mocks.setLinuxAutostart).toHaveBeenCalledWith(true, expect.any(Object))

    mocks.setLinuxAutostart.mockReturnValueOnce({ ok: false, error: 'denied' })
    expect(deps.setLaunchAtLogin(false)).toBe(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'settings',
      'Failed to update launch-at-login setting: denied',
    )
    mocks.setLinuxAutostart.mockReturnValueOnce({ ok: false })
    expect(deps.setLaunchAtLogin(false)).toBe(false)
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'error',
      'settings',
      'Failed to update launch-at-login setting: unknown error',
    )

    mocks.app.isPackaged = false
    expect(deps.setLaunchAtLogin(true)).toBe(false)

    mocks.app.isPackaged = true
    mocks.syncLinuxAutostartExecutable.mockReturnValue({ updated: true })
    await importMain()
    mocks.readyCallback!()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'info',
      'settings',
      'Updated Linux autostart entry for the current executable',
    )
  })

  it('refreshes tray, dock, and Windows overlay indicators with throttling', async () => {
    setPlatform('darwin')
    mocks.getAvailableUpdateVersion.mockReturnValue('2.0.0')
    await importMain()
    expect(mocks.configureUpdater).toHaveBeenCalled()
    mocks.readyCallback!()
    expect(mocks.tray!.setToolTip).toHaveBeenCalledWith('HOMEPOT Agent - Update v2.0.0 available')
    expect(mocks.tray!.setTitle).toHaveBeenCalledWith('Update')
    expect(mocks.app.dock!.setBadge).toHaveBeenCalledWith('1')

    const updaterHooks = mocks.configureUpdater.mock.calls[0][0] as {
      refreshUpdateIndicators: () => void
      prepareAndQuitAndInstall: () => Promise<void>
      stopDeviceProcessesForUpdate: () => void
    }
    mocks.tray!.setToolTip.mockClear()
    updaterHooks.refreshUpdateIndicators()
    expect(mocks.tray!.setToolTip).not.toHaveBeenCalled()

    mocks.getAvailableUpdateVersion.mockReturnValue(null)
    updaterHooks.refreshUpdateIndicators()
    expect(mocks.tray!.setToolTip).toHaveBeenLastCalledWith('HOMEPOT Agent')
    expect(mocks.tray!.setTitle).toHaveBeenLastCalledWith('')
    expect(mocks.app.dock!.setBadge).toHaveBeenLastCalledWith('')

    setPlatform('win32')
    mocks.getAvailableUpdateVersion.mockReturnValue('3.0.0')
    updaterHooks.refreshUpdateIndicators()
    const window = mocks.windows[0]
    expect(window.setOverlayIcon).toHaveBeenCalledWith({ resized: true }, 'Update v3.0.0 available')
    mocks.getAvailableUpdateVersion.mockReturnValue(null)
    updaterHooks.refreshUpdateIndicators()
    expect(window.setOverlayIcon).toHaveBeenLastCalledWith(null, '')

    mocks.getAvailableUpdateVersion.mockReturnValue('4.0.0')
    mocks.nativeImage.createFromPath.mockImplementationOnce(() => {
      throw new Error('icon missing')
    })
    await importMain()
    mocks.readyCallback!()
    expect(mocks.nativeImage.createEmpty).toHaveBeenCalled()
  })

  it('runs updater and agent hooks and handles tray/menu actions', async () => {
    setPlatform('darwin')
    mocks.getAvailableUpdateVersion.mockReturnValue('5.0.0')
    await importMain()
    mocks.readyCallback!()
    const updaterHooks = mocks.configureUpdater.mock.calls[0][0] as {
      prepareAndQuitAndInstall: () => Promise<void>
      stopDeviceProcessesForUpdate: () => void
    }
    updaterHooks.stopDeviceProcessesForUpdate()
    expect(mocks.killEmulator).toHaveBeenCalledTimes(1)
    expect(mocks.killAgent).toHaveBeenCalledTimes(1)

    const prepare = updaterHooks.prepareAndQuitAndInstall()
    await flushPromises()
    await prepare
    expect(mocks.markServiceUpdateInProgress).toHaveBeenCalledTimes(1)
    expect(mocks.stopAgentServiceForUpdate).toHaveBeenCalledTimes(1)
    expect(mocks.killAgent).toHaveBeenCalledTimes(2)
    expect(mocks.quitAndInstallUpdate).toHaveBeenCalledTimes(1)

    const menuTemplate = mocks.menuTemplates.at(-1) as Array<Record<string, unknown>>
    const updateItem = menuTemplate.find((item) => String(item.label).includes('Update'))
    ;(updateItem!.click as () => void)()
    expect(mocks.windows[0].show).toHaveBeenCalled()
    expect(mocks.windows[0].webContents.send).toHaveBeenCalledWith('app:navigate', '/settings')

    const trayClick = mocks.tray!.handlers.click
    trayClick!()
    expect(mocks.windows[0].focus).toHaveBeenCalled()

    const agentHooks = mocks.configureAgentService.mock.calls[0][0] as {
      notifyDeviceUnpaired: () => void
      writeAgentConfig: unknown
      resumeChildAgent: () => void
    }
    const runtimeHooks = mocks.configureAgentRuntime.mock.calls[0][0] as {
      notifyDeviceUnpaired: () => void
    }
    agentHooks.notifyDeviceUnpaired()
    runtimeHooks.notifyDeviceUnpaired()
    expect(mocks.windows[0].webContents.send).toHaveBeenCalledWith('device:unpaired')
    expect(agentHooks.writeAgentConfig).toBeTypeOf('function')
    agentHooks.resumeChildAgent()
    expect(mocks.resetAgentCrashLoop).toHaveBeenCalledTimes(1)
    expect(mocks.startAgentProcess).toHaveBeenCalledTimes(1)
  })

  it('resumes the device agent after a failed update install', async () => {
    setPlatform('darwin')
    await importMain()
    mocks.readyCallback!()
    const updaterHooks = mocks.configureUpdater.mock.calls[0][0] as {
      resumeAfterFailedInstall: () => Promise<void>
    }

    await updaterHooks.resumeAfterFailedInstall()
    expect(mocks.clearServiceUpdateInProgress).toHaveBeenCalledTimes(1)
    expect(mocks.ensureAgentService).toHaveBeenCalledTimes(1)
    expect(mocks.startAgentProcess).not.toHaveBeenCalled()

    mocks.agentServiceInstalled.mockReturnValueOnce(false)
    await updaterHooks.resumeAfterFailedInstall()
    expect(mocks.resetAgentCrashLoop).toHaveBeenCalledTimes(1)
    expect(mocks.startAgentProcess).toHaveBeenCalledTimes(1)

    mocks.agentServiceInstalled.mockReturnValueOnce(true)
    mocks.ensureAgentService.mockResolvedValueOnce({
      installed: false,
      reason: 'elevation unavailable',
    })
    await updaterHooks.resumeAfterFailedInstall()
    expect(mocks.recordAppEvent).toHaveBeenCalledWith(
      'warning',
      'agent',
      'Could not restart the agent service after failed update: elevation unavailable',
    )
    expect(mocks.startAgentProcess).toHaveBeenCalledTimes(2)
  })

  it('quits and skips ready startup without the single-instance lock', async () => {
    mocks.app.requestSingleInstanceLock.mockReturnValue(false)
    await importMain()
    expect(mocks.app.quit).toHaveBeenCalledTimes(1)
    mocks.readyCallback!()
    expect(mocks.registerIpcHandlers).not.toHaveBeenCalled()
    expect(mocks.windows).toHaveLength(0)
  })
})
