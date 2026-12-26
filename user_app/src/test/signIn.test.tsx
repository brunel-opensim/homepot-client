import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import SignIn from '../views/SignIn'
import { AppContext, type AppContextType, type SetupState } from '../context/AppContext'

function renderSignIn(initialSetup: Partial<SetupState> = {}) {
  let setupState: SetupState = {
    siteId: 'site-001',
    deviceName: 'Device-001',
    deviceType: 'pos_terminal',
    deviceOs: 'linux',
    bootstrapKey: '',
    backendUrl: '',
    ...initialSetup,
  }
  const setSetupState = vi.fn((next: SetupState) => {
    setupState = next
  })
  const value: AppContextType = {
    deviceInfo: null,
    setDeviceInfo: vi.fn(),
    isProvisioned: false,
    setIsProvisioned: vi.fn(),
    provisionedChecked: true,
    setupState,
    setSetupState,
    useEmulator: null,
    setUseEmulator: vi.fn(),
    emulatorType: 'linux_pos',
    setEmulatorType: vi.fn(),
    isEmulatorRunning: false,
    setIsEmulatorRunning: vi.fn(),
  }

  render(
    <MemoryRouter initialEntries={['/signin']}>
      <AppContext.Provider value={value}>
        <Routes>
          <Route path="/signin" element={<SignIn />} />
          <Route path="/setup/review" element={<div>Review route</div>} />
          <Route path="/method" element={<div>Method route</div>} />
        </Routes>
      </AppContext.Provider>
    </MemoryRouter>,
  )

  return { getSetupState: () => setupState, setSetupState }
}

describe('SignIn bootstrap key step', () => {
  it('renders the four wizard steps and the current step styling', () => {
    renderSignIn()

    expect(screen.getByText('HOMEPOT Agent')).toBeInTheDocument()
    expect(screen.getByText('Enter bootstrap key')).toBeInTheDocument()
    expect(screen.getByText('Step 3 of 4')).toBeInTheDocument()
    for (const label of ['Device Setup', 'Method', 'Bootstrap Key', 'Complete']) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0)
    }
  })

  it('keeps Next disabled for an empty key and navigates back to Method', () => {
    renderSignIn()

    expect(screen.getByRole('button', { name: /Next/ })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(screen.getByText('Method route')).toBeInTheDocument()
  })

  it('trims and saves the bootstrap key before continuing to review', () => {
    const { getSetupState, setSetupState } = renderSignIn()
    const input = screen.getByPlaceholderText('Paste your bootstrap key')

    fireEvent.change(input, { target: { value: '  bk-abc123  ' } })
    const next = screen.getByRole('button', { name: /Next/ })
    expect(next).toBeEnabled()
    fireEvent.click(next)

    expect(setSetupState).toHaveBeenCalledWith(
      expect.objectContaining({ bootstrapKey: 'bk-abc123' }),
    )
    expect(getSetupState().bootstrapKey).toBe('bk-abc123')
    expect(screen.getByText('Review route')).toBeInTheDocument()
  })

  it('prefills an existing bootstrap key from setup state', () => {
    renderSignIn({ bootstrapKey: 'preexisting-key' })

    expect(screen.getByPlaceholderText('Paste your bootstrap key')).toHaveValue('preexisting-key')
    expect(screen.getByRole('button', { name: /Next/ })).toBeEnabled()
  })
})
