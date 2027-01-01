import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { AppProvider } from '../context/AppProvider'
import { clearAllCachedTelemetry, setCachedTelemetry } from '../services/telemetryCache'
import { emitPermissionsChanged } from '../services/permissionsEvents'
import HomeDashboard from '../views/HomeDashboard'
import DeviceInfo from '../views/DeviceInfo'
import Permissions from '../views/Permissions'

const mockFetch = vi.fn()
globalThis.fetch = mockFetch

const mockAndroidAgent = vi.hoisted(() => ({
  available: false,
  status: vi.fn(),
  start: vi.fn(),
  stop: vi.fn(),
  cleanup: vi.fn(),
  checkAppUpdate: vi.fn(),
  startAppUpdate: vi.fn(),
  addListener: vi.fn(),
}))

vi.mock('../services/androidAgentAvailability', () => ({
  isAndroidNativeAgentAvailable: () => mockAndroidAgent.available,
}))

vi.mock('../services/androidAgentLifecycle', () => ({
  getAndroidAgentStatus: (...args: unknown[]) => mockAndroidAgent.status(...args),
  startAndroidAgent: (...args: unknown[]) => mockAndroidAgent.start(...args),
  stopAndroidAgent: (...args: unknown[]) => mockAndroidAgent.stop(...args),
  cleanupAndroidAgent: (...args: unknown[]) => mockAndroidAgent.cleanup(...args),
}))

vi.mock('../services/androidAgentUpdates', () => ({
  checkAndroidAppUpdate: (...args: unknown[]) => mockAndroidAgent.checkAppUpdate(...args),
  startAndroidAppUpdate: (...args: unknown[]) => mockAndroidAgent.startAppUpdate(...args),
  getRecentAndroidLogs: vi.fn().mockResolvedValue([]),
}))

vi.mock('../services/androidAgentEvents', () => ({
  recordAndroidAppEvent: vi.fn().mockResolvedValue(undefined),
  addAndroidAgentListener: (...args: unknown[]) => mockAndroidAgent.addListener(...args),
}))

beforeEach(() => {
  // The telemetry cache is module-level (persists across renders); clear it so
  // tests are isolated from each other.
  clearAllCachedTelemetry()
  mockAndroidAgent.available = false
  mockAndroidAgent.status.mockReset()
  mockAndroidAgent.start.mockReset()
  mockAndroidAgent.stop.mockReset()
  mockAndroidAgent.cleanup.mockReset()
  mockAndroidAgent.checkAppUpdate.mockReset()
  mockAndroidAgent.checkAppUpdate.mockResolvedValue({
    status: 'available',
    version: '0.3.61',
    currentVersion: '0.3.60',
    message: '',
  })
  mockAndroidAgent.startAppUpdate.mockReset()
  mockAndroidAgent.addListener.mockReset()
  mockAndroidAgent.addListener.mockResolvedValue(null)
})

vi.mock('../services/credentialStorage', () => ({
  credentialStorage: {
    getDeviceId: vi.fn().mockResolvedValue('test-device'),
    getApiKey: vi.fn().mockResolvedValue('test-key'),
    getMetadata: vi.fn().mockResolvedValue('mock-value'),
    isProvisioned: vi.fn().mockResolvedValue(true),
    clear: vi.fn().mockResolvedValue(undefined),
  },
}))

function ok(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))
}

function renderWithProviders(ui: React.ReactElement) {
  return render(
    <MemoryRouter initialEntries={['/home']}>
      <AppProvider>{ui}</AppProvider>
    </MemoryRouter>,
  )
}

function setLocalAgentStatus(status: Record<string, unknown> | null): void {
  const target = window as unknown as {
    electronAPI?: Record<string, unknown>
  }
  if (status === null) {
    delete target.electronAPI
    return
  }
  target.electronAPI = {
    agent: { status: vi.fn().mockResolvedValue(status) },
  }
}

describe('HomeDashboard', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  afterEach(() => {
    setLocalAgentStatus(null)
    vi.useRealTimers()
  })

  function statusOk(overrides: Partial<{ lifecycle_state: string; connectivity_state: string; health_state: string; last_heartbeat_at: string | null }> = {}) {
    return ok({
      data: {
        lifecycle_state: 'active',
        connectivity_state: 'online',
        health_state: 'good',
        last_heartbeat_at: '2026-08-03T12:34:56.000Z',
        ...overrides,
      },
    })
  }

  function metricsOk(overrides: Partial<{ cpu_percent: number | null; memory_percent: number | null; disk_percent: number | null; network_latency_ms: number | null; uptime_seconds: number | null; timestamp: string | null }> = {}) {
    return ok({
      data: {
        cpu_percent: 42,
        memory_percent: 61,
        disk_percent: 28,
        network_latency_ms: 12.5,
        uptime_seconds: 3725,
        timestamp: '2026-08-03T12:34:56.000Z',
        ...overrides,
      },
    })
  }

  function routeDeviceApi(status: Promise<Response>, metrics: Promise<Response> = metricsOk(), failStatus = false) {
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/permissions')) {
        return ok({ data: { permissions: {}, capabilities: {} } })
      }
      if (String(url).includes('/metrics')) {
        return metrics
      }
      if (String(url).includes('/status')) {
        return failStatus ? Promise.reject(new Error('Network error')) : status
      }
      return ok({ data: [] })
    })
  }

  it('renders header and gauges', async () => {
    routeDeviceApi(statusOk())
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('HOMEPOT Agent')).toBeInTheDocument()
    expect(await screen.findByText('SECURE — ONLINE')).toBeInTheDocument()
    expect(screen.queryByText(/Lifecycle:/)).not.toBeInTheDocument()
    expect(screen.queryByText('good')).not.toBeInTheDocument()
    expect(screen.getByText('Device Resource Usage')).toBeInTheDocument()
    expect(screen.queryByText('Agent Resource Usage')).not.toBeInTheDocument()
    expect(screen.getByText('CPU')).toBeInTheDocument()
    expect(screen.getByText('Memory')).toBeInTheDocument()
    expect(screen.getByText('Disk')).toBeInTheDocument()
  })

  it('renders live metrics from backend', async () => {
    routeDeviceApi(statusOk())
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('42%')).toBeInTheDocument()
    expect(await screen.findByText('61%')).toBeInTheDocument()
    expect(await screen.findByText('28%')).toBeInTheDocument()
    expect(screen.getByText('12.5ms')).toBeInTheDocument()
    expect(screen.getByText('1h 2m')).toBeInTheDocument()
  })

  it('renders backend heartbeat timestamp', async () => {
    routeDeviceApi(statusOk())
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('SECURE — ONLINE')).toBeInTheDocument()
    const expected = new Date('2026-08-03T12:34:56.000Z').toLocaleTimeString('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
    expect(screen.getByText(expected)).toBeInTheDocument()
  })

  it('shows offline state when backend returns offline', async () => {
    routeDeviceApi(statusOk({ connectivity_state: 'offline', last_heartbeat_at: null }))
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('OFFLINE')).toBeInTheDocument()
  })

  it('shows browser-specific guidance in an ordinary Android browser', async () => {
    const originalUserAgent = navigator.userAgent
    Object.defineProperty(navigator, 'userAgent', {
      value: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36',
      configurable: true,
    })
    try {
      routeDeviceApi(statusOk({ connectivity_state: 'offline', last_heartbeat_at: null }))
      renderWithProviders(<HomeDashboard />)
      expect(await screen.findByText(/does not include the embedded agent runtime/i)).toBeInTheDocument()
      expect(screen.getByText(/Install the Android APK/i)).toBeInTheDocument()
      expect(screen.queryByText('Agent Runtime')).not.toBeInTheDocument()
    } finally {
      Object.defineProperty(navigator, 'userAgent', { value: originalUserAgent, configurable: true })
    }
  })

  it('does not render an Agent Runtime card on Android home', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.status.mockResolvedValue({
      state: 'running',
      running: true,
      runtimeVersion: '0.3.58',
      osDetails: 'Android 14',
      lastHeartbeat: '2026-12-20T10:00:00Z',
      lastBackendError: null,
      restartCount: 2,
      pushTokenPresent: false,
      pushAvailable: false,
      pushChannel: 'unavailable',
      pollingFallback: true,
      batteryOptimizationIgnored: false,
      provisioned: true,
      deviceId: 'test-device',
      siteId: 'site-1',
      unpaired: false,
      notificationPermission: true,
    })
    routeDeviceApi(statusOk())
    renderWithProviders(<HomeDashboard />)

    expect(await screen.findByText('SECURE — ONLINE')).toBeInTheDocument()
    expect(screen.queryByText('Agent Runtime')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Open battery settings' })).not.toBeInTheDocument()
  })

  it('shows connecting while a resumed device reconnects', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let statusCalls = 0
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/permissions')) {
        return ok({ data: { permissions: {}, capabilities: {} } })
      }
      if (String(url).includes('/metrics')) return metricsOk()
      if (String(url).includes('/status')) {
        statusCalls += 1
        return statusOk(
          statusCalls === 1
            ? { lifecycle_state: 'suspended', connectivity_state: 'offline', last_heartbeat_at: null }
            : { lifecycle_state: 'active', connectivity_state: 'offline', last_heartbeat_at: null },
        )
      }
      return ok({ data: [] })
    })

    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('DEVICE SUSPENDED')).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(await screen.findByText('CONNECTING…')).toBeInTheDocument()
  })

  it('shows suspended banner when lifecycle is suspended', async () => {
    routeDeviceApi(statusOk({ lifecycle_state: 'suspended', connectivity_state: 'offline', last_heartbeat_at: null }))
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('DEVICE SUSPENDED')).toBeInTheDocument()
  })

  it('renders TabBar with navigation links', async () => {
    routeDeviceApi(statusOk())
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('Home')).toBeInTheDocument()
    expect(screen.getByText('Perms')).toBeInTheDocument()
    expect(screen.getByText('Logs')).toBeInTheDocument()
    expect(screen.getByText('Settings')).toBeInTheDocument()
  })

it('shows unknown state when fetch fails', async () => {
    routeDeviceApi(statusOk(), metricsOk(), true)
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('CONNECTING…')).toBeInTheDocument()
  })

  it('shows offline when the status poll fails and the last heartbeat is stale', async () => {
    // Reproduces the lost-internet case: the app has a cached ONLINE snapshot,
    // then every status request fails. The badge must stop claiming ONLINE.
    setCachedTelemetry(
      'test-device',
      {
        lifecycle_state: 'active',
        connectivity_state: 'online',
        health_state: 'good',
        last_heartbeat_at: new Date(Date.now() - 10 * 60_000).toISOString(),
      },
      null,
    )
    routeDeviceApi(statusOk(), metricsOk(), true)
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('OFFLINE')).toBeInTheDocument()
  })

  it('shows server unreachable with local agent healthy during a server outage', async () => {
    setLocalAgentStatus({
      running: true,
      pid: 123,
      mode: 'child',
      localHealth: 'healthy',
      healthy: true,
      lastHeartbeatAt: new Date().toISOString(),
    })
    routeDeviceApi(statusOk(), metricsOk(), true)
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('SERVER UNREACHABLE — AGENT HEALTHY')).toBeInTheDocument()
    expect(
      screen.getByText(/Local agent is healthy; the Dashboard server cannot be reached/i),
    ).toBeInTheDocument()
  })

  it('shows offline and local-agent-stopped guidance when the agent is down', async () => {
    setLocalAgentStatus({
      running: false,
      pid: null,
      mode: 'child',
      localHealth: 'stopped',
      healthy: false,
      lastHeartbeatAt: null,
    })
    routeDeviceApi(statusOk(), metricsOk(), true)
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('OFFLINE')).toBeInTheDocument()
    expect(
      screen.getByText(/Local agent is not running on this device/i),
    ).toBeInTheDocument()
  })

  it('keeps backend offline visible but notes a healthy local agent when heartbeat is missing', async () => {
    setLocalAgentStatus({
      running: true,
      pid: 123,
      mode: 'child',
      localHealth: 'healthy',
      healthy: true,
      lastHeartbeatAt: new Date().toISOString(),
    })
    routeDeviceApi(statusOk({ connectivity_state: 'offline', last_heartbeat_at: null }))
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('OFFLINE')).toBeInTheDocument()
    expect(
      screen.getByText(/Local agent is healthy; waiting for the Dashboard/i),
    ).toBeInTheDocument()
  })

  it('prefers online state when backend and local agent are both healthy', async () => {
    setLocalAgentStatus({
      running: true,
      pid: 123,
      mode: 'child',
      localHealth: 'healthy',
      healthy: true,
      lastHeartbeatAt: new Date().toISOString(),
    })
    routeDeviceApi(statusOk())
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('SECURE — ONLINE')).toBeInTheDocument()
    expect(screen.queryByText(/Local agent is healthy/i)).not.toBeInTheDocument()
  })

  it('shows connecting when the status poll fails but the heartbeat is recent', async () => {
    setCachedTelemetry(
      'test-device',
      {
        lifecycle_state: 'active',
        connectivity_state: 'online',
        health_state: 'good',
        last_heartbeat_at: new Date().toISOString(),
      },
      null,
    )
    routeDeviceApi(statusOk(), metricsOk(), true)
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('CONNECTING…')).toBeInTheDocument()
  })

  it('does not prompt for access when Android manage_access and Monitor are granted', async () => {
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/permissions')) {
        return ok({
          data: {
            permissions: {
              root_access: false,
              manage_access: true,
              command_execution: true,
              filesystem_access: true,
              process_monitoring: true,
              network_monitoring: true,
            },
            capabilities: {
              root_access: false,
              manage_access: true,
              command_execution: true,
              filesystem_access: true,
              process_monitoring: true,
              network_monitoring: true,
            },
          },
        })
      }
      if (String(url).includes('/metrics')) return metricsOk()
      if (String(url).includes('/status')) return statusOk()
      return ok({ data: [] })
    })
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('SECURE — ONLINE')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.queryByText(/Grant Monitor & Manage access/)).not.toBeInTheDocument(),
    )
  })

  it('shows offline when the browser reports it lost connectivity', async () => {
    routeDeviceApi(statusOk({ last_heartbeat_at: new Date().toISOString() }))
    renderWithProviders(<HomeDashboard />)
    expect(await screen.findByText('SECURE — ONLINE')).toBeInTheDocument()

    fireEvent(window, new Event('offline'))
    expect(await screen.findByText('OFFLINE')).toBeInTheDocument()
  })

  it('clears polling timers, network listeners, and permission subscriptions on unmount', async () => {
    const setIntervalSpy = vi.spyOn(globalThis, 'setInterval')
    const clearIntervalSpy = vi.spyOn(globalThis, 'clearInterval')
    const addSpy = vi.spyOn(window, 'addEventListener')
    const removeSpy = vi.spyOn(window, 'removeEventListener')
    try {
      routeDeviceApi(statusOk())
      const view = renderWithProviders(<HomeDashboard />)
      expect(await screen.findByText('SECURE — ONLINE')).toBeInTheDocument()
      const intervalIds = setIntervalSpy.mock.results
        .filter((result) => result.type === 'return')
        .map((result) => result.value)
      const onlineListener = addSpy.mock.calls.find(([type]) => type === 'online')
      const offlineListener = addSpy.mock.calls.find(([type]) => type === 'offline')
      expect(intervalIds.length).toBeGreaterThan(0)
      expect(onlineListener).toBeTruthy()
      expect(offlineListener).toBeTruthy()

      view.unmount()

      for (const id of intervalIds) {
        expect(clearIntervalSpy).toHaveBeenCalledWith(id)
      }
      expect(removeSpy).toHaveBeenCalledWith('online', onlineListener![1])
      expect(removeSpy).toHaveBeenCalledWith('offline', offlineListener![1])

      const callsBefore = mockFetch.mock.calls.length
      await act(async () => {
        emitPermissionsChanged()
        await new Promise((resolve) => setTimeout(resolve, 0))
      })
      expect(mockFetch.mock.calls.length).toBe(callsBefore)
    } finally {
      setIntervalSpy.mockRestore()
      clearIntervalSpy.mockRestore()
      addSpy.mockRestore()
      removeSpy.mockRestore()
    }
  })
})

describe('DeviceInfo', () => {
  beforeEach(() => {
    mockFetch.mockReset()
  })

  afterEach(() => {
    delete (window as unknown as { electronAPI?: unknown }).electronAPI
  })

  function routeDeviceApi(device: unknown, deviceFails = false) {
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/permissions')) {
        return ok({ data: { permissions: {}, capabilities: {} } })
      }
      if (String(url).includes('/unpair')) {
        if (deviceFails) return Promise.reject(new Error('Network error'))
        return ok({
          status: 'success',
          message: 'ok',
          device_id: 'test-device',
          lifecycle_state: 'unpaired',
          connectivity_state: 'offline',
          disconnected_at: '2026-08-03T12:34:56.000Z',
          confirmed: true,
        })
      }
      if (deviceFails) return Promise.reject(new Error('Network error'))
      return ok(device)
    })
  }

  function installUpdateApi(overrides: {
    seed?: unknown
    updateNow?: () => Promise<unknown>
    checkForUpdates?: () => Promise<unknown>
  } = {}) {
    const updateNow = overrides.updateNow
      ? vi.fn(overrides.updateNow)
      : vi.fn().mockResolvedValue({ status: 'checking' })
    const checkForUpdates = overrides.checkForUpdates
      ? vi.fn(overrides.checkForUpdates)
      : vi.fn().mockResolvedValue({ status: 'checking' })
    ;(window as unknown as { electronAPI?: unknown }).electronAPI = {
      device: {
        identity: vi.fn().mockResolvedValue({ deviceId: 'test-device', machineId: 'mac-1' }),
        dna: vi.fn().mockResolvedValue({ hostname: 'test-mac', platform: 'darwin', release: 'x', mac: '00:00', ip: '127.0.0.1' }),
      },
      app: {
        getVersion: vi.fn().mockResolvedValue('0.1.0'),
        getRecentLogs: vi.fn().mockResolvedValue([]),
        updateNow,
        checkForUpdates,
        getUpdateState: vi.fn().mockResolvedValue(
          overrides.seed ?? { state: { kind: 'idle' }, currentVersion: '0.1.0', mode: 'source' },
        ),
      },
      updates: {
        onStatus: vi.fn().mockReturnValue(() => {}),
      },
    } as never
    return { updateNow, checkForUpdates }
  }

  it('renders DNA table with backend data', async () => {
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Backend Device',
      site_id: 'site-001',
      device_type: 'pos_terminal',
      mac_address: '00:11:22:33:44:55',
      local_ip: '192.168.1.100',
      wan_ip: '203.0.113.10',
      os_details: 'linux',
      firmware_version: '1.0.0',
      lifecycle_state: 'active',
      connectivity_state: 'online',
    })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText('HOMEPOT Agent')).toBeInTheDocument()
    expect(await screen.findByText('Backend Device')).toBeInTheDocument()
    expect(screen.getByText('site-001')).toBeInTheDocument()
    expect(screen.getByText('00:11:22:33:44:55')).toBeInTheDocument()
    expect(screen.getByText('192.168.1.100')).toBeInTheDocument()
    expect(screen.getByText('Linux')).toBeInTheDocument()
    expect(screen.getByText('Pos Terminal')).toBeInTheDocument()
    expect(screen.getByText('Active')).toBeInTheDocument()
  })

  it('renders fallback values when backend fetch fails', async () => {
    const credStorageModule = await import('../services/credentialStorage')
    vi.mocked(credStorageModule.credentialStorage.getMetadata).mockResolvedValue(null)
    routeDeviceApi(null, true)
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText('HOMEPOT Agent')).toBeInTheDocument()
    expect(await screen.findByText('My-Device')).toBeInTheDocument()
    expect(screen.getAllByText('—')).toHaveLength(3) // MAC, IP, Site ID fallbacks
    expect(screen.getByText('Web')).toBeInTheDocument()
  })

  it('renders unpair button', async () => {
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'linux',
      lifecycle_state: 'active',
    })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText('HOMEPOT Agent')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: /Disconnect & Unpair Device$/ })).toBeInTheDocument()
  })

  it('does not render an Agent Runtime card or start/stop controls in settings', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.status.mockResolvedValue({
      state: 'running',
      running: true,
      runtimeVersion: '0.3.58',
      osDetails: 'Android 14',
      lastHeartbeat: '2026-12-20T10:00:00Z',
      lastBackendError: null,
      restartCount: 0,
      pushTokenPresent: false,
      pushAvailable: false,
      pushChannel: 'unavailable',
      pollingFallback: true,
      batteryOptimizationIgnored: true,
      provisioned: true,
      deviceId: 'test-device',
      siteId: 'site-1',
      unpaired: false,
      notificationPermission: true,
    })
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
    })
    renderWithProviders(<DeviceInfo />)

    expect(await screen.findByText('HOMEPOT Agent')).toBeInTheDocument()
    expect(screen.queryByText('Agent Runtime')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Start agent' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Stop agent' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Open battery settings' })).not.toBeInTheDocument()
  })

  it('stops and cleans the native Android agent before clearing credentials on unpair', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.stop.mockResolvedValue({})
    mockAndroidAgent.cleanup.mockResolvedValue({})
    const credStorageModule = await import('../services/credentialStorage')
    vi.mocked(credStorageModule.credentialStorage.clear).mockClear()
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
      connectivity_state: 'offline',
    })
    renderWithProviders(<DeviceInfo />)
    fireEvent.click(await screen.findByRole('button', { name: /Disconnect & Unpair Device$/ }))
    fireEvent.click(await screen.findByRole('button', { name: /Yes, Unpair/ }))

    await waitFor(() => expect(mockAndroidAgent.cleanup).toHaveBeenCalledTimes(1))
    expect(mockAndroidAgent.stop).toHaveBeenCalled()
    expect(vi.mocked(credStorageModule.credentialStorage.clear)).toHaveBeenCalled()
    const stopOrder = mockAndroidAgent.stop.mock.invocationCallOrder[0]
    const cleanupOrder = mockAndroidAgent.cleanup.mock.invocationCallOrder[0]
    const clearOrder = vi.mocked(credStorageModule.credentialStorage.clear).mock.invocationCallOrder[0]
    expect(stopOrder).toBeLessThan(cleanupOrder)
    expect(cleanupOrder).toBeLessThan(clearOrder)
  })

  it('completes local teardown when the Dashboard says the device is already unpaired', async () => {
    const credStorageModule = await import('../services/credentialStorage')
    vi.mocked(credStorageModule.credentialStorage.clear).mockClear()
    const device = {
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
      connectivity_state: 'offline',
    }
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/permissions')) {
        return ok({ data: { permissions: {}, capabilities: {} } })
      }
      if (String(url).includes('/unpair')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              detail:
                "Device lifecycle state is 'unpaired'; only 'active' or 'pending' devices may authenticate",
            }),
            { status: 403 },
          ),
        )
      }
      return ok(device)
    })
    renderWithProviders(<DeviceInfo />)
    fireEvent.click(await screen.findByRole('button', { name: /Disconnect & Unpair Device$/ }))
    fireEvent.click(await screen.findByRole('button', { name: /Yes, Unpair/ }))

    await waitFor(() =>
      expect(credStorageModule.credentialStorage.clear).toHaveBeenCalled(),
    )
    expect(await screen.findByText('Disconnected')).toBeInTheDocument()
    expect(screen.queryByText('Unpair failed')).not.toBeInTheDocument()
  })

  it('performs a local reset with revocation pending when the Dashboard returns 500', async () => {
    const credStorageModule = await import('../services/credentialStorage')
    vi.mocked(credStorageModule.credentialStorage.clear).mockClear()
    const device = {
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
      connectivity_state: 'offline',
    }
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/permissions')) {
        return ok({ data: { permissions: {}, capabilities: {} } })
      }
      if (String(url).includes('/unpair')) {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: 'Internal Server Error' }), {
            status: 500,
          }),
        )
      }
      return ok(device)
    })
    renderWithProviders(<DeviceInfo />)
    fireEvent.click(await screen.findByRole('button', { name: /Disconnect & Unpair Device$/ }))
    fireEvent.click(await screen.findByRole('button', { name: /Yes, Unpair/ }))

    await waitFor(() =>
      expect(credStorageModule.credentialStorage.clear).toHaveBeenCalled(),
    )
    expect(await screen.findByText(/Local reset/)).toBeInTheDocument()
    expect(screen.getByText(/server revocation pending/)).toBeInTheDocument()
    expect(screen.queryByText('Unpair failed')).not.toBeInTheDocument()
  })

  it('reports an error without completing teardown when native cleanup fails', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.stop.mockResolvedValue({})
    mockAndroidAgent.cleanup.mockRejectedValue(new Error('Native cleanup failed'))
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
      connectivity_state: 'offline',
    })
    renderWithProviders(<DeviceInfo />)
    fireEvent.click(await screen.findByRole('button', { name: /Disconnect & Unpair Device$/ }))
    fireEvent.click(await screen.findByRole('button', { name: /Yes, Unpair/ }))

    expect(await screen.findByText(/Native cleanup failed/)).toBeInTheDocument()
    expect(screen.getByText('Unpair failed')).toBeInTheDocument()
  })

  it('stops the emulator and agent on unpair', async () => {
    const emulatorStop = vi.fn().mockResolvedValue(true)
    const agentStop = vi.fn().mockResolvedValue(true)
    const emulatorCleanup = vi.fn().mockResolvedValue(0)
    const agentCleanup = vi.fn().mockResolvedValue(0)
    ;(window as unknown as { electronAPI?: unknown }).electronAPI = {
      device: {
        identity: vi.fn().mockResolvedValue({ deviceId: 'test-device', machineId: 'mac-1' }),
        dna: vi.fn().mockResolvedValue({ hostname: 'test-mac', platform: 'darwin', release: 'x', mac: '00:00', ip: '127.0.0.1' }),
      },
      app: {
        getVersion: vi.fn().mockResolvedValue('1.0.0'),
        getRecentLogs: vi.fn().mockResolvedValue([]),
      },
      emulator: { stop: emulatorStop, cleanup: emulatorCleanup },
      agent: { stop: agentStop, cleanup: agentCleanup },
    } as never

    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'linux',
      lifecycle_state: 'active',
      connectivity_state: 'offline',
    })
    renderWithProviders(<DeviceInfo />)
    fireEvent.click(await screen.findByRole('button', { name: /Disconnect & Unpair Device$/ }))
    fireEvent.click(await screen.findByRole('button', { name: /Yes, Unpair/ }))

    await waitFor(() => expect(emulatorStop).toHaveBeenCalled())
    expect(agentStop).toHaveBeenCalled()
    await waitFor(() => expect(emulatorCleanup).toHaveBeenCalled())
    expect(agentCleanup).toHaveBeenCalled()
    expect(await screen.findByText(/Disconnected/)).toBeInTheDocument()
    delete (window as unknown as { electronAPI?: unknown }).electronAPI
  })

  it('renders the Update app button by default', async () => {
    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByRole('button', { name: /Update app/ })).toBeInTheDocument()
  })

  it('checks the Android update feed on open and shows the desktop Up to date card', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.checkAppUpdate.mockResolvedValue({
      status: 'up-to-date',
      currentVersion: '0.3.60',
      message: '',
    })
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
    })
    renderWithProviders(<DeviceInfo />)

    expect(await screen.findByText('Up to date')).toBeInTheDocument()
    expect(screen.getByText('v0.3.60')).toBeInTheDocument()
    expect(mockAndroidAgent.checkAppUpdate).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(mockAndroidAgent.checkAppUpdate).toHaveBeenCalledTimes(2))
    expect(mockAndroidAgent.startAppUpdate).not.toHaveBeenCalled()
  })

  it('starts a native Android update from settings', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.startAppUpdate.mockResolvedValue(true)
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
    })
    renderWithProviders(<DeviceInfo />)
    fireEvent.click(await screen.findByRole('button', { name: /Update app/ }))
    await waitFor(() => expect(mockAndroidAgent.startAppUpdate).toHaveBeenCalledTimes(1))
    expect(await screen.findByText(/Downloading update; confirm installation/)).toBeInTheDocument()
  })

  it('updates Android UI state from nested native appUpdateStatus payloads', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.startAppUpdate.mockResolvedValue(true)
    let listener: ((data: unknown) => void) | undefined
    mockAndroidAgent.addListener.mockImplementation(
      (event: string, callback: (data: unknown) => void) => {
        if (event === 'appUpdateStatus') listener = callback
        return Promise.resolve({ remove: vi.fn() })
      },
    )
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
    })
    renderWithProviders(<DeviceInfo />)
    await waitFor(() => expect(listener).toBeDefined())
    fireEvent.click(await screen.findByRole('button', { name: /Update app/ }))
    await waitFor(() => expect(mockAndroidAgent.startAppUpdate).toHaveBeenCalledTimes(1))
    expect(await screen.findByText(/Downloading update; confirm installation/)).toBeInTheDocument()

    await act(async () => {
      listener?.({
        event: 'appUpdateStatus',
        payload: { status: 'error', message: 'Checksum mismatch' },
      })
    })
    expect(await screen.findByText('Checksum mismatch')).toBeInTheDocument()
  })

  it('does not show a Roll back app action in Settings', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.status.mockResolvedValue({
      state: 'running',
      running: true,
      runtimeVersion: '0.3.58',
      osDetails: 'Android 14',
      lastHeartbeat: null,
      lastBackendError: null,
      restartCount: 0,
      pushTokenPresent: false,
      pushAvailable: false,
      pushChannel: 'unavailable',
      pollingFallback: true,
      batteryOptimizationIgnored: true,
      provisioned: true,
      deviceId: 'test-device',
      siteId: 'site-1',
      unpaired: false,
      notificationPermission: true,
      rollbackSupported: true,
    })
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
    })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText('HOMEPOT Agent')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Roll back app/ })).not.toBeInTheDocument()
    expect(screen.queryByText(/rollback feed/i)).not.toBeInTheDocument()
  })

  it('does not overwrite a newer native update status with the start acknowledgment', async () => {
    mockAndroidAgent.available = true
    let resolveStart: (value: boolean) => void = () => {}
    mockAndroidAgent.startAppUpdate.mockImplementation(
      () =>
        new Promise<boolean>((resolve) => {
          resolveStart = resolve
        }),
    )
    let listener: ((data: unknown) => void) | undefined
    mockAndroidAgent.addListener.mockImplementation(
      (event: string, callback: (data: unknown) => void) => {
        if (event === 'appUpdateStatus') listener = callback
        return Promise.resolve({ remove: vi.fn() })
      },
    )
    routeDeviceApi({
      device_id: 'test-device',
      name: 'Test Device',
      device_type: 'pos_terminal',
      os_details: 'android',
      lifecycle_state: 'active',
    })
    renderWithProviders(<DeviceInfo />)
    await waitFor(() => expect(listener).toBeDefined())
    fireEvent.click(await screen.findByRole('button', { name: /Update app/ }))
    await waitFor(() => expect(mockAndroidAgent.startAppUpdate).toHaveBeenCalledTimes(1))

    await act(async () => {
      listener?.({
        event: 'appUpdateStatus',
        payload: { status: 'error', message: 'Network down' },
      })
    })
    expect(await screen.findByText('Network down')).toBeInTheDocument()

    await act(async () => {
      resolveStart(true)
    })
    expect(screen.getByText('Network down')).toBeInTheDocument()
    expect(screen.queryByText(/Downloading update; confirm installation/)).not.toBeInTheDocument()
  })

  it('refreshes the update state when Settings opens', async () => {
    const { checkForUpdates } = installUpdateApi()
    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText('HOMEPOT Agent')).toBeInTheDocument()
    await waitFor(() => expect(checkForUpdates).toHaveBeenCalledTimes(1))
  })

  it('refreshes desktop update state periodically and applies pushed status events', async () => {
    const { checkForUpdates } = installUpdateApi()
    const api = (window as unknown as {
      electronAPI: {
        updates: { onStatus: ReturnType<typeof vi.fn> }
      }
    }).electronAPI
    let pushStatus: ((payload: unknown) => void) | undefined
    const unsubscribe = vi.fn()
    api.updates.onStatus.mockImplementation((callback: (payload: unknown) => void) => {
      pushStatus = callback
      return unsubscribe
    })
    const intervalSpy = vi.spyOn(window, 'setInterval')
    const clearIntervalSpy = vi.spyOn(window, 'clearInterval')
    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    const view = renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText('HOMEPOT Agent')).toBeInTheDocument()
    await waitFor(() => expect(checkForUpdates).toHaveBeenCalledTimes(1))

    await act(async () => {
      pushStatus?.({
        state: { kind: 'not-available' },
        lastCheckedAt: new Date().toISOString(),
      })
    })
    expect(await screen.findByText('Up to date')).toBeInTheDocument()

    const intervalIndex = intervalSpy.mock.calls.findIndex(([, ms]) => ms === 60_000)
    expect(intervalIndex).toBeGreaterThanOrEqual(0)
    const intervalCall = intervalSpy.mock.calls[intervalIndex]
    const intervalId = intervalSpy.mock.results[intervalIndex].value
    checkForUpdates.mockClear()
    await act(async () => {
      ;(intervalCall[0] as () => void)()
      await Promise.resolve()
    })
    await waitFor(() => expect(checkForUpdates).toHaveBeenCalled())

    view.unmount()
    expect(clearIntervalSpy).toHaveBeenCalledWith(intervalId)
    expect(unsubscribe).toHaveBeenCalled()
    checkForUpdates.mockClear()
    await act(async () => {
      ;(intervalCall[0] as () => void)()
      await Promise.resolve()
    })
    expect(checkForUpdates).not.toHaveBeenCalled()
    intervalSpy.mockRestore()
    clearIntervalSpy.mockRestore()
  })

  it('does not refresh while a download is in progress', async () => {
    const { checkForUpdates } = installUpdateApi({
      seed: {
        state: { kind: 'downloading', percent: 40 },
        currentVersion: '0.1.0',
        mode: 'packaged',
      },
    })
    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText(/Downloading/)).toBeInTheDocument()
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(checkForUpdates).not.toHaveBeenCalled()
  })

  it('does not re-check when the state was refreshed recently', async () => {
    const { checkForUpdates } = installUpdateApi({
      seed: {
        state: { kind: 'not-available' },
        currentVersion: '0.1.0',
        mode: 'packaged',
        lastCheckedAt: new Date().toISOString(),
      },
    })
    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText('Up to date')).toBeInTheDocument()
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(checkForUpdates).not.toHaveBeenCalled()
  })

  it('reads and toggles the start-at-login switch', async () => {
    const getLoginItemSettings = vi.fn().mockResolvedValue({ enabled: true, supported: true })
    const setLoginItemSettings = vi.fn().mockResolvedValue({ enabled: false, ok: true })
    ;(window as unknown as { electronAPI?: unknown }).electronAPI = {
      device: {
        identity: vi.fn().mockResolvedValue({ deviceId: 'test-device', machineId: 'mac-1' }),
        dna: vi.fn().mockResolvedValue({ hostname: 'test-mac', platform: 'darwin', release: 'x', mac: '00:00', ip: '127.0.0.1' }),
      },
      app: {
        getVersion: vi.fn().mockResolvedValue('0.1.0'),
        getRecentLogs: vi.fn().mockResolvedValue([]),
        getLoginItemSettings,
        setLoginItemSettings,
      },
      updates: { onStatus: vi.fn().mockReturnValue(() => {}) },
    } as never

    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    renderWithProviders(<DeviceInfo />)
    const toggle = await screen.findByRole('switch', { name: /Start at login/ })
    expect(toggle).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText('Starts hidden in the tray when you sign in')).toBeInTheDocument()
    expect(getLoginItemSettings).toHaveBeenCalled()
    fireEvent.click(toggle)
    await waitFor(() => expect(setLoginItemSettings).toHaveBeenCalledWith(false))
    await waitFor(() => expect(toggle).toHaveAttribute('aria-checked', 'false'))
    expect(
      screen.getByText('Opens manually — the app will not start when you sign in'),
    ).toBeInTheDocument()
  })

  it('shows a disabled reason and offers a Retry', async () => {
    const { updateNow } = installUpdateApi({
      seed: { state: { kind: 'idle' }, currentVersion: '0.1.0', mode: 'none' },
      updateNow: () =>
        Promise.resolve({ status: 'disabled', currentVersion: '0.1.0', message: 'No update channel is configured' }),
    })
    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    renderWithProviders(<DeviceInfo />)
    fireEvent.click(await screen.findByRole('button', { name: /Update app/ }))
    expect(await screen.findByText('Automatic updates are not enabled for this build')).toBeInTheDocument()
    expect(screen.getByText('No update channel is configured')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Retry/ }))
    expect(updateNow).toHaveBeenCalledTimes(2)
  })

  it('offers a one-shot source update when an update is available', async () => {
    const { updateNow } = installUpdateApi({
      seed: {
        state: {
          kind: 'available',
          version: 'v0.1.1',
          detail: '3 commits behind origin/main',
          channel: 'source',
        },
        currentVersion: '0.1.0',
        mode: 'source',
      },
      updateNow: () => Promise.resolve({ status: 'updating' }),
    })
    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText(/v0\.1\.1 available/)).toBeInTheDocument()
    expect(screen.getByText(/3 commits behind origin\/main/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Update app from source/ }))
    await waitFor(() => expect(updateNow).toHaveBeenCalledTimes(1))
  })

  it('shows an installing state after an update is downloaded', async () => {
    installUpdateApi({
      seed: { state: { kind: 'downloaded', version: '0.1.1', detail: 'Source updated — restart to apply' }, currentVersion: '0.1.0', mode: 'source' },
    })
    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText(/Installing update v0\.1\.1/)).toBeInTheDocument()
    expect(screen.getByText('Source updated — restart to apply')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Restart to finish/ })).not.toBeInTheDocument()
  })

  it('shows an up-to-date status with a Check again action', async () => {
    installUpdateApi({
      seed: { state: { kind: 'not-available' }, currentVersion: '0.1.0', mode: 'packaged' },
    })
    routeDeviceApi({ device_id: 'test-device', name: 'Test Device', device_type: 'pos_terminal', os_details: 'linux', lifecycle_state: 'active' })
    renderWithProviders(<DeviceInfo />)
    expect(await screen.findByText('Up to date')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Check again/ })).toBeInTheDocument()
  })
})

describe('Permissions', () => {
  beforeEach(() => {
    mockFetch.mockReset()
    vi.useFakeTimers({ shouldAdvanceTime: true })
  })

  afterEach(() => {
    vi.useRealTimers()
    delete (window as unknown as { electronAPI?: unknown }).electronAPI
  })

  it('keeps elevation installed when switching monitor off also clears manage', async () => {
    const install = vi.fn().mockResolvedValue({ installed: true, reason: null })
    const deprovision = vi.fn().mockResolvedValue({ deprovisioned: true, reason: null })
    ;(window as unknown as { electronAPI?: unknown }).electronAPI = {
      elevation: { install, deprovision, supported: vi.fn(), status: vi.fn() },
    } as never

    const allOn = {
      data: {
        permissions: {
          command_execution: true,
          filesystem_access: true,
          process_monitoring: true,
          network_monitoring: true,
          root_access: true,
        },
        capabilities: {
          command_execution: true,
          filesystem_access: true,
          process_monitoring: true,
          network_monitoring: true,
          root_access: true,
        },
      },
    }
    mockFetch.mockImplementation(() => ok(allOn))

    const { container } = renderWithProviders(<Permissions />)
    await vi.advanceTimersByTimeAsync(100)
    expect(await screen.findByText('Permissions & Access Control')).toBeInTheDocument()

    // The two unnamed toggle buttons (monitor, then manage) are the only
    // buttons without text (TabBar buttons all carry labels).
    const toggles = Array.from(container.querySelectorAll('button')).filter(
      (b) => !b.textContent || b.textContent.trim() === '',
    )
    expect(toggles).toHaveLength(2)
    fireEvent.click(toggles[0]) // Monitor off -> cascades Manage off

    await waitFor(() => {
      const patch = mockFetch.mock.calls.find(
        ([, init]) => init?.method === 'PATCH',
      )
      expect(patch).toBeDefined()
      const body = JSON.parse(String(patch?.[1].body))
      expect(body.permissions.root_access).toBe(false)
      expect(body.permissions.command_execution).toBe(false)
    })
    expect(install).not.toHaveBeenCalled()
    // Revoking Manage updates backend consent only; the local elevation layer
    // and boot-time service remain so the device stays connected.
    expect(deprovision).not.toHaveBeenCalled()
  })

  it('enables the Manage toggle for Android manage_access without OS elevation', async () => {
    const install = vi.fn().mockResolvedValue({ installed: true, reason: null })
    const deprovision = vi.fn().mockResolvedValue({ deprovisioned: true, reason: null })
    ;(window as unknown as { electronAPI?: unknown }).electronAPI = {
      elevation: { install, deprovision, supported: vi.fn(), status: vi.fn() },
    } as never

    const androidState = {
      data: {
        permissions: {
          root_access: false,
          manage_access: false,
          command_execution: true,
          filesystem_access: true,
          process_monitoring: true,
          network_monitoring: true,
        },
        capabilities: {
          root_access: false,
          manage_access: true,
          command_execution: true,
          filesystem_access: true,
          process_monitoring: true,
          network_monitoring: true,
        },
      },
    }
    mockFetch.mockImplementation(() => ok(androidState))

    const { container } = renderWithProviders(<Permissions />)
    await vi.advanceTimersByTimeAsync(100)
    expect(await screen.findByText('Permissions & Access Control')).toBeInTheDocument()
    expect(screen.getByText(/Android does not grant root access/)).toBeInTheDocument()

    const toggles = Array.from(container.querySelectorAll('button')).filter(
      (b) => !b.textContent || b.textContent.trim() === '',
    )
    expect(toggles).toHaveLength(2)
    expect(toggles[1]).not.toBeDisabled()
    fireEvent.click(toggles[1])

    await waitFor(() => {
      const patch = mockFetch.mock.calls.find(
        ([, init]) => init?.method === 'PATCH',
      )
      expect(patch).toBeDefined()
      expect(JSON.parse(String(patch?.[1].body))).toEqual({
        permissions: { manage_access: true },
      })
    })
    expect(install).not.toHaveBeenCalled()
    expect(deprovision).not.toHaveBeenCalled()
  })

  it('clears Android manage_access when Monitor is switched off', async () => {
    const androidState = {
      data: {
        permissions: {
          root_access: false,
          manage_access: true,
          command_execution: true,
          filesystem_access: true,
          process_monitoring: true,
          network_monitoring: true,
        },
        capabilities: {
          root_access: false,
          manage_access: true,
          command_execution: true,
          filesystem_access: true,
          process_monitoring: true,
          network_monitoring: true,
        },
      },
    }
    mockFetch.mockImplementation(() => ok(androidState))

    const { container } = renderWithProviders(<Permissions />)
    await vi.advanceTimersByTimeAsync(100)
    expect(await screen.findByText('Permissions & Access Control')).toBeInTheDocument()

    const toggles = Array.from(container.querySelectorAll('button')).filter(
      (b) => !b.textContent || b.textContent.trim() === '',
    )
    fireEvent.click(toggles[0])

    await waitFor(() => {
      const patch = mockFetch.mock.calls.find(
        ([, init]) => init?.method === 'PATCH',
      )
      expect(patch).toBeDefined()
      const body = JSON.parse(String(patch?.[1].body))
      expect(body.permissions.manage_access).toBe(false)
      expect(body.permissions.command_execution).toBe(false)
      expect(body.permissions.root_access).toBeUndefined()
    })
  })

  it('shows override notice when server permissions change externally', async () => {
    mockFetch.mockImplementation(() =>
      ok({
        data: {
          permissions: { root_access: true },
          capabilities: { root_access: true },
        },
      }),
    )
    renderWithProviders(<Permissions />)
    await vi.advanceTimersByTimeAsync(100) // creds-ready interval fires initial load
    expect(await screen.findByText('Permissions & Access Control')).toBeInTheDocument()

    mockFetch.mockImplementation(() =>
      ok({
        data: {
          permissions: { root_access: false },
          capabilities: { root_access: true },
        },
      }),
    )
    await vi.advanceTimersByTimeAsync(15000) // background refresh detects change
    expect(await screen.findByText(/operator or administrator has updated/)).toBeInTheDocument()
  })

  it('does not show override notice when permissions are unchanged', async () => {
    mockFetch.mockImplementation(() =>
      ok({
        data: {
          permissions: { root_access: true },
          capabilities: { root_access: true },
        },
      }),
    )
    renderWithProviders(<Permissions />)
    await vi.advanceTimersByTimeAsync(100)
    expect(await screen.findByText('Permissions & Access Control')).toBeInTheDocument()
    await vi.advanceTimersByTimeAsync(15000)
    expect(screen.queryByText(/operator or administrator has updated/)).not.toBeInTheDocument()
  })
})
