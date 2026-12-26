import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { useApp } from '../context/AppContext'

const mocks = vi.hoisted(() => ({
  isProvisioned: vi.fn(),
  getDeviceId: vi.fn(),
  getApiKey: vi.fn(),
  clear: vi.fn(),
  verifyDeviceCredentials: vi.fn(),
  addAndroidAgentListener: vi.fn(),
}))

vi.mock('../services/credentialStorage', () => ({
  credentialStorage: {
    isProvisioned: (...args: unknown[]) => mocks.isProvisioned(...args),
    getDeviceId: (...args: unknown[]) => mocks.getDeviceId(...args),
    getApiKey: (...args: unknown[]) => mocks.getApiKey(...args),
    clear: (...args: unknown[]) => mocks.clear(...args),
  },
}))

vi.mock('../services/api', () => ({
  verifyDeviceCredentials: (...args: unknown[]) => mocks.verifyDeviceCredentials(...args),
}))

vi.mock('../services/androidAgentEvents', () => ({
  addAndroidAgentListener: (...args: unknown[]) => mocks.addAndroidAgentListener(...args),
}))

import { AppProvider } from '../context/AppProvider'

function Probe() {
  const app = useApp()
  return (
    <div>
      <span>site:{app.setupState.siteId}</span>
      <span>key:{app.setupState.bootstrapKey}</span>
      <span>name:{app.setupState.deviceName}</span>
      <span>type:{app.setupState.deviceType}</span>
      <span>os:{app.setupState.deviceOs}</span>
      <span>provisioned:{String(app.isProvisioned)}</span>
      <span>checked:{String(app.provisionedChecked)}</span>
    </div>
  )
}

function renderProvider() {
  return render(
    <MemoryRouter initialEntries={['/home']}>
      <Routes>
        <Route
          path="/home"
          element={
            <AppProvider>
              <Probe />
            </AppProvider>
          }
        />
        <Route path="/setup" element={<div>Setup route</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  mocks.isProvisioned.mockReset()
  mocks.getDeviceId.mockReset()
  mocks.getApiKey.mockReset()
  mocks.clear.mockReset()
  mocks.verifyDeviceCredentials.mockReset()
  mocks.addAndroidAgentListener.mockReset()
  mocks.isProvisioned.mockResolvedValue(false)
  mocks.clear.mockResolvedValue(undefined)
  mocks.addAndroidAgentListener.mockResolvedValue(null)
})

afterEach(() => {
  delete (window as unknown as { electronAPI?: unknown }).electronAPI
  vi.restoreAllMocks()
})

describe('AppProvider', () => {
  it('prefills setup state and reacts to Electron remote unpair', async () => {
    const unsubscribe = vi.fn()
    let onUnpaired: (() => void) | undefined
    ;(window as unknown as { electronAPI?: unknown }).electronAPI = {
      app: {
        prefill: {
          siteId: 'site-1',
          bootstrapKey: 'key-1',
          deviceName: 'POS-1',
          deviceType: 'pos',
          osDetails: 'linux',
        },
      },
      device: {
        onUnpaired: vi.fn((callback: () => void) => {
          onUnpaired = callback
          return unsubscribe
        }),
      },
    }
    mocks.isProvisioned.mockRejectedValueOnce(new Error('storage unavailable'))

    const view = renderProvider()

    expect(await screen.findByText('site:site-1')).toBeInTheDocument()
    expect(screen.getByText('key:key-1')).toBeInTheDocument()
    expect(screen.getByText('name:POS-1')).toBeInTheDocument()
    expect(screen.getByText('type:pos')).toBeInTheDocument()
    expect(screen.getByText('os:linux')).toBeInTheDocument()
    expect(await screen.findByText('checked:true')).toBeInTheDocument()
    expect(screen.getByText('provisioned:false')).toBeInTheDocument()

    expect(onUnpaired).toBeDefined()
    await act(async () => {
      onUnpaired?.()
    })
    expect(await screen.findByText('Setup route')).toBeInTheDocument()
    expect(mocks.clear).toHaveBeenCalledTimes(1)
    view.unmount()
    expect(unsubscribe).toHaveBeenCalled()
  })

  it('clears credentials and navigates to setup on Android remote unpair', async () => {
    let onUnpaired: (() => void) | undefined
    const remove = vi.fn().mockResolvedValue(undefined)
    mocks.addAndroidAgentListener.mockImplementation((_event: string, callback: () => void) => {
      onUnpaired = callback
      return Promise.resolve({ remove })
    })

    renderProvider()
    await screen.findByText('checked:true')
    await waitFor(() => expect(onUnpaired).toBeDefined())

    await act(async () => {
      onUnpaired?.()
    })

    expect(await screen.findByText('Setup route')).toBeInTheDocument()
    expect(mocks.clear).toHaveBeenCalledTimes(1)
  })

  it('removes an Android listener that resolves after unmount', async () => {
    let resolveListener: ((handle: { remove: () => Promise<void> }) => void) | undefined
    const remove = vi.fn().mockResolvedValue(undefined)
    mocks.addAndroidAgentListener.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveListener = resolve
        }),
    )

    const view = renderProvider()
    await screen.findByText('checked:true')
    view.unmount()

    await act(async () => {
      resolveListener?.({ remove })
      await Promise.resolve()
    })

    expect(remove).toHaveBeenCalledTimes(1)
  })
})
