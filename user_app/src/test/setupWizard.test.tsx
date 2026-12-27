import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { AppProvider } from '../context/AppProvider'
import SetupWizard from '../views/SetupWizard'

const mockFetch = vi.fn()
globalThis.fetch = mockFetch
const originalUserAgent = navigator.userAgent

const mockAndroidAgent = vi.hoisted(() => ({
  available: false,
  status: vi.fn(),
  start: vi.fn(),
  stop: vi.fn(),
  cleanup: vi.fn(),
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
  startAndroidAppUpdate: (...args: unknown[]) => mockAndroidAgent.startAppUpdate(...args),
  getRecentAndroidLogs: vi.fn().mockResolvedValue([]),
}))

vi.mock('../services/androidAgentEvents', () => ({
  recordAndroidAppEvent: vi.fn().mockResolvedValue(undefined),
  addAndroidAgentListener: (...args: unknown[]) => mockAndroidAgent.addListener(...args),
}))

function setupFetchMock(available = true) {
  mockFetch.mockImplementation((url: string) => {
    if (String(url).includes('/verify-bootstrap')) {
      return Promise.resolve(
        new Response(JSON.stringify({ data: { verified: true } }), { status: 200 }),
      )
    }
    if (String(url).includes('/check-name')) {
      return Promise.resolve(
        new Response(JSON.stringify({ data: { available } }), { status: 200 }),
      )
    }
    return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }))
  })
}

function renderSetup() {
  return renderSetupAt('/setup')
}

function renderSetupAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppProvider>
        <SetupWizard />
      </AppProvider>
    </MemoryRouter>,
  )
}

function selectThemeOption(trigger: RegExp, option: string) {
  fireEvent.click(screen.getByRole('button', { name: trigger }))
  fireEvent.click(screen.getByRole('option', { name: option }))
}

function fillRequiredFields() {
  fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-001' } })
  fireEvent.change(screen.getByPlaceholderText('Enter your Bootstrap Key'), { target: { value: 'bk-abc123' } })
  fireEvent.change(screen.getByPlaceholderText('e.g. Device-001'), { target: { value: 'Device-001' } })
  selectThemeOption(/Device Role/, 'POS Terminal')
}

async function proceedToMethod() {
  fillRequiredFields()
  expect(await screen.findByText('Site credentials verified')).toBeInTheDocument()
  expect(await screen.findByText('Name available')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /next/i }))
  expect(await screen.findByText('Setup Method')).toBeInTheDocument()
}

async function proceedToEmulatorReview(profile?: RegExp) {
  await proceedToMethod()
  fireEvent.click(screen.getByRole('button', { name: /launch simulated device \(desktop app\)/i }))
  fireEvent.click(screen.getByRole('button', { name: /next/i }))
  expect(await screen.findByText('Configure Simulated Device')).toBeInTheDocument()
  if (profile) fireEvent.click(screen.getByRole('button', { name: profile }))
  fireEvent.click(screen.getByRole('button', { name: /next/i }))
  expect(await screen.findByText('Review Settings')).toBeInTheDocument()
}

afterEach(() => {
  Object.defineProperty(navigator, 'userAgent', { value: originalUserAgent, configurable: true })
  delete (navigator as { userAgentData?: unknown }).userAgentData
  delete window.electronAPI
})

beforeEach(() => {
  mockFetch.mockReset()
  setupFetchMock(true)
  mockAndroidAgent.available = false
  mockAndroidAgent.status.mockReset()
  mockAndroidAgent.start.mockReset()
  mockAndroidAgent.stop.mockReset()
  mockAndroidAgent.cleanup.mockReset()
  mockAndroidAgent.startAppUpdate.mockReset()
  mockAndroidAgent.addListener.mockReset()
  mockAndroidAgent.addListener.mockResolvedValue(null)
})

describe('SetupWizard Step 1', () => {
  it('renders Device Name label with a consistent example placeholder', () => {
    renderSetup()
    expect(screen.getByText('Device Name')).toBeInTheDocument()
    expect(screen.getByPlaceholderText('e.g. Device-001')).toBeInTheDocument()
    expect(screen.queryByText('Hostname')).not.toBeInTheDocument()
  })

  it('shows a Select a role placeholder first in the themed Device Role list', () => {
    renderSetup()
    const deviceRole = screen.getByRole('button', { name: /Device Role/ })
    expect(deviceRole).toHaveTextContent('Select a role')
    fireEvent.click(deviceRole)
    expect(screen.getAllByRole('option')[0]).toHaveTextContent('Select a role')
  })

  it('offers Phone as an Android device role', () => {
    renderSetup()
    selectThemeOption(/Operating System/, 'Android')
    fireEvent.click(screen.getByRole('button', { name: /Device Role/ }))
    expect(screen.getByRole('option', { name: 'Phone' })).toBeInTheDocument()
  })

  it('requires an explicit device role before Next is enabled', async () => {
    renderSetup()
    fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-001' } })
    fireEvent.change(screen.getByPlaceholderText('Enter your Bootstrap Key'), { target: { value: 'bk-abc123' } })
    expect(await screen.findByText('Site credentials verified')).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText('e.g. Device-001'), { target: { value: 'Device-001' } })
    expect(await screen.findByText('Name available')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /next/i })).toBeDisabled()
  })

  it('clears an invalid role when the operating system changes', async () => {
    renderSetup()
    selectThemeOption(/Operating System/, 'Android')
    selectThemeOption(/Device Role/, 'Phone')
    expect(screen.getByRole('button', { name: /Device Role/ })).toHaveTextContent('Phone')
    selectThemeOption(/Operating System/, 'macOS')
    expect(screen.getByRole('button', { name: /Device Role/ })).toHaveTextContent('Select a role')
  })

  it('filters device roles using the auto-detected macOS family', async () => {
    window.electronAPI = {
      device: {
        dna: vi.fn().mockResolvedValue({
          hostname: 'macbook',
          platform: 'darwin',
          release: '27.3.0',
          productVersion: '27.3.1',
          mac: '00:00:00:00:00:00',
          ip: '127.0.0.1',
        }),
      },
    } as unknown as NonNullable<Window['electronAPI']>
    renderSetup()
    expect(await screen.findByText('Detected: macOS 27.3.1')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Device Role/ }))
    expect(screen.getByRole('option', { name: 'Laptop' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Desktop' })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: 'Phone' })).not.toBeInTheDocument()
    expect(screen.queryByRole('option', { name: 'Tablet' })).not.toBeInTheDocument()
  })

  it('defaults Operating System to Auto-detect', () => {
    renderSetup()
    const deviceOs = screen.getByRole('button', { name: /Operating System/ })
    expect(deviceOs).toHaveTextContent('Auto-detect')
    fireEvent.click(deviceOs)
    expect(screen.getByRole('option', { name: 'Auto-detect' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(screen.getByRole('option', { name: 'Windows' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Android' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Web Browser' })).toBeInTheDocument()
  })

  it('keeps Next disabled until credentials and name are verified', async () => {
    renderSetup()
    const next = screen.getByRole('button', { name: /next/i })
    expect(next).toBeDisabled()
    fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-001' } })
    expect(screen.getByText(/enter the bootstrap key provided/i)).toBeInTheDocument()
    expect(screen.getByPlaceholderText('e.g. Device-001')).toBeDisabled()
    fireEvent.change(screen.getByPlaceholderText('Enter your Bootstrap Key'), { target: { value: 'bk-abc123' } })
    expect(next).toBeDisabled()
    expect(await screen.findByText('Site credentials verified')).toBeInTheDocument()
    expect(screen.getByPlaceholderText('e.g. Device-001')).toBeEnabled()
    fireEvent.change(screen.getByPlaceholderText('e.g. Device-001'), { target: { value: 'Device-001' } })
    expect(next).toBeDisabled()
    selectThemeOption(/Device Role/, 'POS Terminal')
    expect(next).toBeDisabled()
    expect(await screen.findByText('Name available')).toBeInTheDocument()
    expect(next).toBeEnabled()
  })

  it('shows the dev key hint for emulator testing', () => {
    renderSetup()
    expect(screen.getByText(/homepot-dev-emulator-key/)).toBeInTheDocument()
  })

  it('shows name availability feedback', async () => {
    renderSetup()
    fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-001' } })
    fireEvent.change(screen.getByPlaceholderText('Enter your Bootstrap Key'), { target: { value: 'bk-abc123' } })
    expect(await screen.findByText('Site credentials verified')).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText('e.g. Device-001'), { target: { value: 'Device-001' } })
    expect(await screen.findByText('Name available')).toBeInTheDocument()
  })

  it('blocks Next when the device name is already in use', async () => {
    setupFetchMock(false)
    renderSetup()
    const next = screen.getByRole('button', { name: /next/i })
    fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-001' } })
    fireEvent.change(screen.getByPlaceholderText('Enter your Bootstrap Key'), { target: { value: 'bk-abc123' } })
    expect(await screen.findByText('Site credentials verified')).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText('e.g. Device-001'), { target: { value: 'Device-001' } })
    selectThemeOption(/Device Role/, 'POS Terminal')
    expect(next).toBeDisabled()
    expect(await screen.findByText(/already in use/)).toBeInTheDocument()
    expect(next).toBeDisabled()
  })

  it('keeps the name locked when site credentials are invalid', async () => {
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/verify-bootstrap')) {
        return Promise.resolve(
          new Response(JSON.stringify({ data: { verified: false } }), { status: 200 }),
        )
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }))
    })
    renderSetup()
    fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-001' } })
    fireEvent.change(screen.getByPlaceholderText('Enter your Bootstrap Key'), { target: { value: 'wrong-key' } })
    expect(await screen.findByText(/Site ID or bootstrap key is incorrect/)).toBeInTheDocument()
    expect(screen.getByPlaceholderText('e.g. Device-001')).toBeDisabled()
    expect(screen.getByRole('button', { name: /next/i })).toBeDisabled()
  })

  it('clears downstream verification when site credentials change', async () => {
    renderSetup()
    fillRequiredFields()
    expect(await screen.findByText('Site credentials verified')).toBeInTheDocument()
    expect(await screen.findByText('Name available')).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-002' } })
    expect(screen.queryByText('Site credentials verified')).not.toBeInTheDocument()
    expect(screen.queryByText('Name available')).not.toBeInTheDocument()
    expect(screen.getByPlaceholderText('e.g. Device-001')).toBeDisabled()
    expect(screen.getByRole('button', { name: /next/i })).toBeDisabled()
  })

  it('resolves the auto-detected OS before proceeding', async () => {
    Object.defineProperty(navigator, 'userAgentData', { value: { platform: 'Android' }, configurable: true })
    renderSetup()
    fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-001' } })
    fireEvent.change(screen.getByPlaceholderText('Enter your Bootstrap Key'), { target: { value: 'bk-abc123' } })
    expect(await screen.findByText('Site credentials verified')).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText('e.g. Device-001'), { target: { value: 'Device-001' } })
    selectThemeOption(/Device Role/, 'POS Terminal')
    expect(await screen.findByText('Name available')).toBeInTheDocument()
    expect(
      await screen.findByText(/Detected: Android/i),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Operating System/ })).toHaveTextContent(
      'Auto-detect',
    )
    fireEvent.click(screen.getByRole('button', { name: /next/i }))
    expect(await screen.findByText('Setup Method')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(screen.getByRole('button', { name: /Operating System/ })).toHaveTextContent('Android')
  })

  it('prefers the native Electron OS over browser detection', async () => {
    Object.defineProperty(navigator, 'userAgentData', { value: { platform: 'Windows' }, configurable: true })
    window.electronAPI = {
      device: {
        dna: vi.fn().mockResolvedValue({
          hostname: 'device-001',
          platform: 'linux',
          release: '6.8.0',
          mac: '00:00:00:00:00:00',
          ip: '127.0.0.1',
        }),
      },
    } as unknown as NonNullable<Window['electronAPI']>
    renderSetup()
    fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-001' } })
    fireEvent.change(screen.getByPlaceholderText('Enter your Bootstrap Key'), { target: { value: 'bk-abc123' } })
    expect(await screen.findByText('Site credentials verified')).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText('e.g. Device-001'), { target: { value: 'Device-001' } })
    selectThemeOption(/Device Role/, 'POS Terminal')
    expect(await screen.findByText('Name available')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /next/i }))
    expect(await screen.findByText('Setup Method')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(screen.getByRole('button', { name: /Operating System/ })).toHaveTextContent(
      'Linux 6.8.0',
    )
  })

  it('prefers the native Android release over the frozen WebView user agent', async () => {
    Object.defineProperty(navigator, 'userAgent', {
      value: 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36',
      configurable: true,
    })
    mockAndroidAgent.available = true
    mockAndroidAgent.status.mockResolvedValue({
      osDetails: 'Android 17',
      state: 'stopped',
      running: false,
    })
    renderSetup()
    fireEvent.change(screen.getByPlaceholderText('Enter your Site ID'), { target: { value: 'site-001' } })
    fireEvent.change(screen.getByPlaceholderText('Enter your Bootstrap Key'), { target: { value: 'bk-abc123' } })
    expect(await screen.findByText('Site credentials verified')).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText('e.g. Device-001'), { target: { value: 'Device-001' } })
    selectThemeOption(/Device Role/, 'POS Terminal')
    expect(await screen.findByText('Name available')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /next/i }))
    expect(await screen.findByText('Setup Method')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(screen.getByRole('button', { name: /Operating System/ })).toHaveTextContent(
      'Android 17',
    )
  })
})

describe('SetupWizard Method', () => {
  it('returns direct visits without completed setup data to Step 1', async () => {
    renderSetupAt('/method')
    expect(await screen.findByPlaceholderText('Enter your Site ID')).toBeInTheDocument()
  })

  it('uses verified setup details for a real device without asking for the key again', async () => {
    renderSetup()
    await proceedToMethod()
    const realDevice = screen.getByRole('button', { name: /set up a real device/i })
    expect(realDevice).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByText('Step 2 of 4')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /next/i })).toBeDisabled()
    fireEvent.click(realDevice)
    expect(realDevice).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('Step 2 of 3')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /next/i }))
    expect(await screen.findByText('Review Settings')).toBeInTheDocument()
    expect(screen.queryByText('Enter bootstrap key')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    expect(await screen.findByText('Setup Method')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /set up a real device/i })).toHaveAttribute('aria-pressed', 'true')
  })

  it('labels the desktop simulator clearly without the Android shell message', async () => {
    Object.defineProperty(navigator, 'userAgent', {
      value: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36',
      configurable: true,
    })
    renderSetup()
    await proceedToMethod()
    expect(screen.getByRole('button', { name: /launch simulated device \(desktop app\)/i })).toBeInTheDocument()
    expect(screen.getByText(/requires the Electron desktop app/i)).toBeInTheDocument()
    expect(screen.queryByText(/does not include the embedded agent runtime/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/embedded agent runtime is included/i)).not.toBeInTheDocument()
  })

  it('does not show the Android shell note on desktop', async () => {
    renderSetup()
    await proceedToMethod()
    expect(screen.queryByText(/does not include the embedded agent runtime/i)).not.toBeInTheDocument()
  })

  it('routes emulator selection to emulator configuration', async () => {
    renderSetup()
    await proceedToMethod()
    const emulator = screen.getByRole('button', { name: /launch simulated device \(desktop app\)/i })
    fireEvent.click(emulator)
    expect(emulator).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('Step 2 of 4')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /next/i }))
    expect(await screen.findByText('Configure Simulated Device')).toBeInTheDocument()
  })
})

describe('SetupWizard Emulator Review', () => {
  it('returns direct visits without completed setup data to Step 1', async () => {
    renderSetupAt('/setup/review')
    expect(await screen.findByPlaceholderText('Enter your Site ID')).toBeInTheDocument()
  })

  it('shows the selected emulator identity and blocks launch in browser mode', async () => {
    renderSetup()
    await proceedToEmulatorReview()
    expect(screen.getByRole('link', { name: /Device Setup/ })).toHaveAttribute('href', '/setup')
    expect(screen.getByRole('link', { name: /Method/ })).toHaveAttribute('href', '/method')
    expect(screen.getByRole('link', { name: /Simulator/ })).toHaveAttribute('href', '/emulator')
    expect(screen.getByRole('link', { name: /Complete/ })).toHaveAttribute('href', '/setup/review')
    expect(screen.getByText('Simulated Device Profile')).toBeInTheDocument()
    expect(screen.getByText('Simulated device (desktop app)')).toBeInTheDocument()
    expect(screen.getByText('Linux POS')).toBeInTheDocument()
    expect(screen.getByText(/Pos Terminal/i)).toBeInTheDocument()
    expect(screen.getByText('Linux 6.8.0 (Debian 12)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Launch Simulated Device' })).toBeDisabled()
    expect(screen.getByText(/Simulated device launch requires the Electron desktop app/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    expect(await screen.findByText('Configure Simulated Device')).toBeInTheDocument()
  })

  it('does not show Android shell guidance on the physical-device review step', async () => {
    mockAndroidAgent.available = true
    Object.defineProperty(navigator, 'userAgent', {
      value: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36',
      configurable: true,
    })
    renderSetup()
    await proceedToMethod()
    fireEvent.click(screen.getByRole('button', { name: /set up a real device/i }))
    fireEvent.click(screen.getByRole('button', { name: /next/i }))
    expect(await screen.findByText('Review Settings')).toBeInTheDocument()
    expect(screen.queryByText(/embedded agent runtime is included/i)).not.toBeInTheDocument()
  })

  it('starts the embedded agent after provisioning on native Android', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.start.mockResolvedValue({
      state: 'starting',
      running: true,
      lastBackendError: null,
    })
    vi.stubEnv('DEV', false)
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/verify-bootstrap')) {
        return Promise.resolve(
          new Response(JSON.stringify({ data: { verified: true } }), { status: 200 }),
        )
      }
      if (String(url).includes('/check-name')) {
        return Promise.resolve(
          new Response(JSON.stringify({ data: { available: true } }), { status: 200 }),
        )
      }
      if (String(url).includes('/bootstrap-provision')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ data: { device_id: 'android-dev-1', api_key: 'key-1', site_id: 'site-001' } }),
            { status: 200 },
          ),
        )
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }))
    })
    try {
      renderSetup()
      await proceedToMethod()
      fireEvent.click(screen.getByRole('button', { name: /set up a real device/i }))
      fireEvent.click(screen.getByRole('button', { name: /next/i }))
      expect(await screen.findByText('Review Settings')).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Complete Setup' }))
      await vi.waitFor(() => expect(mockAndroidAgent.start).toHaveBeenCalledTimes(1))
    } finally {
      vi.unstubAllEnvs()
    }
  })

  it('provisions with the backend in Vite dev mode when running inside Electron', async () => {
    const agentStart = vi.fn().mockResolvedValue({ started: true })
    window.electronAPI = {
      agent: { start: agentStart },
    } as unknown as NonNullable<Window['electronAPI']>
    vi.stubEnv('DEV', true)
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/verify-bootstrap')) {
        return Promise.resolve(
          new Response(JSON.stringify({ data: { verified: true } }), { status: 200 }),
        )
      }
      if (String(url).includes('/check-name')) {
        return Promise.resolve(
          new Response(JSON.stringify({ data: { available: true } }), { status: 200 }),
        )
      }
      if (String(url).includes('/bootstrap-provision')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ data: { device_id: 'DEVICE-REAL-1', api_key: 'key-1', site_id: 'site-001' } }),
            { status: 200 },
          ),
        )
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }))
    })
    try {
      renderSetup()
      await proceedToMethod()
      fireEvent.click(screen.getByRole('button', { name: /set up a real device/i }))
      fireEvent.click(screen.getByRole('button', { name: /next/i }))
      expect(await screen.findByText('Review Settings')).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Complete Setup' }))
      await vi.waitFor(() => expect(agentStart).toHaveBeenCalledTimes(1))
      const provisionCalls = mockFetch.mock.calls.filter(([url]) =>
        String(url).includes('/bootstrap-provision'),
      )
      expect(provisionCalls).toHaveLength(1)
      expect(JSON.parse(String(provisionCalls[0][1].body))).toMatchObject({
        site_id: 'site-001',
        bootstrap_key: 'bk-abc123',
        device_name: 'Device-001',
        device_type: 'pos_terminal',
        device_role: 'pos',
      })
      expect(localStorage.getItem('homepot_device_id')).toBe('DEVICE-REAL-1')
    } finally {
      vi.unstubAllEnvs()
    }
  })

  it('keeps provisioning and reports an embedded agent start failure', async () => {
    mockAndroidAgent.available = true
    mockAndroidAgent.start.mockRejectedValue(new Error('Credential storage unavailable'))
    vi.stubEnv('DEV', false)
    mockFetch.mockImplementation((url: string) => {
      if (String(url).includes('/verify-bootstrap')) {
        return Promise.resolve(
          new Response(JSON.stringify({ data: { verified: true } }), { status: 200 }),
        )
      }
      if (String(url).includes('/check-name')) {
        return Promise.resolve(
          new Response(JSON.stringify({ data: { available: true } }), { status: 200 }),
        )
      }
      if (String(url).includes('/bootstrap-provision')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ data: { device_id: 'android-dev-1', api_key: 'key-1', site_id: 'site-001' } }),
            { status: 200 },
          ),
        )
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }))
    })
    try {
      renderSetup()
      await proceedToMethod()
      fireEvent.click(screen.getByRole('button', { name: /set up a real device/i }))
      fireEvent.click(screen.getByRole('button', { name: /next/i }))
      expect(await screen.findByText('Review Settings')).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Complete Setup' }))
      expect(await screen.findByText(/embedded agent could not start/i)).toBeInTheDocument()
      expect(await screen.findByRole('button', { name: 'Continue to Dashboard' })).toBeInTheDocument()
      const provisionCalls = () =>
        mockFetch.mock.calls.filter(([url]) => String(url).includes('/bootstrap-provision')).length
      expect(provisionCalls()).toBe(1)
      fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
      expect(await screen.findByText('Setup Method')).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: /next/i }))
      expect(await screen.findByText('Review Settings')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Continue to Dashboard' })).toBeInTheDocument()
      expect(provisionCalls()).toBe(1)
    } finally {
      vi.unstubAllEnvs()
    }
  })

  it('navigates to reached setup pages from the progress links', async () => {
    renderSetup()
    await proceedToEmulatorReview()
    fireEvent.click(screen.getByRole('link', { name: /Method/ }))
    expect(await screen.findByText('Setup Method')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /launch simulated device \(desktop app\)/i })).toHaveAttribute('aria-pressed', 'true')
  })

  it('launches the selected emulator through Electron with verified setup details', async () => {
    const start = vi.fn().mockResolvedValue({ deviceId: 'pos-001', apiKey: 'api-key-001' })
    window.electronAPI = {
      emulator: { start },
    } as unknown as NonNullable<Window['electronAPI']>
    renderSetup()
    await proceedToEmulatorReview()
    const launch = screen.getByRole('button', { name: 'Launch Simulated Device' })
    expect(launch).toBeEnabled()
    fireEvent.click(launch)
    await vi.waitFor(() => {
      expect(start).toHaveBeenCalledWith(expect.objectContaining({
        emulatorType: 'linux_pos',
        siteId: 'site-001',
        bootstrapKey: 'bk-abc123',
        deviceName: 'Device-001',
        deviceType: 'pos_terminal',
      }))
    })
  })

  it('shows Android identity when the Android POS profile is selected', async () => {
    renderSetup()
    await proceedToEmulatorReview(/Android POS/i)
    expect(screen.getByText('Android POS')).toBeInTheDocument()
    expect(screen.getByText(/Pos Terminal/i)).toBeInTheDocument()
    expect(screen.getByText('Android 14')).toBeInTheDocument()
  })

  it('removes theme dropdown document listeners on unmount', () => {
    const view = renderSetup()
    const addSpy = vi.spyOn(document, 'addEventListener')
    const removeSpy = vi.spyOn(document, 'removeEventListener')
    try {
      fireEvent.click(screen.getByRole('button', { name: /Device Role/ }))
      const pointerListener = addSpy.mock.calls.find(([type]) => type === 'pointerdown')
      const keyListener = addSpy.mock.calls.find(([type]) => type === 'keydown')
      expect(pointerListener).toBeTruthy()
      expect(keyListener).toBeTruthy()

      view.unmount()

      expect(removeSpy).toHaveBeenCalledWith('pointerdown', pointerListener![1])
      expect(removeSpy).toHaveBeenCalledWith('keydown', keyListener![1])
    } finally {
      addSpy.mockRestore()
      removeSpy.mockRestore()
    }
  })
})
