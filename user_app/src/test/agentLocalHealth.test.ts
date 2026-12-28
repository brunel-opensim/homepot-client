import { describe, it, expect, vi, afterEach } from 'vitest'
import {
  fetchDesktopAgentHealth,
  hasDesktopAgentBridge,
} from '../services/agentLocalHealth'

type ElectronTestWindow = {
  electronAPI?: {
    agent?: {
      status?: () => Promise<Record<string, unknown>>
    }
  }
}

function testWindow(): ElectronTestWindow {
  return window as unknown as ElectronTestWindow
}

afterEach(() => {
  delete testWindow().electronAPI
})

describe('desktop local agent health', () => {
  it('returns null and reports no bridge outside Electron', async () => {
    expect(hasDesktopAgentBridge()).toBe(false)
    await expect(fetchDesktopAgentHealth()).resolves.toBeNull()
  })

  it('normalizes the Electron agent status payload', async () => {
    testWindow().electronAPI = {
      agent: {
        status: vi.fn().mockResolvedValue({
          running: true,
          mode: 'service',
          localHealth: 'healthy',
          healthy: true,
          lastHeartbeatAt: null,
        }),
      },
    }
    expect(hasDesktopAgentBridge()).toBe(true)
    await expect(fetchDesktopAgentHealth()).resolves.toEqual({
      running: true,
      healthy: true,
      status: 'healthy',
      mode: 'service',
      lastHeartbeatAt: null,
    })
  })

  it('falls back to running/stopped defaults and handles IPC failures', async () => {
    testWindow().electronAPI = {
      agent: {
        status: vi.fn().mockResolvedValue({ running: true }),
      },
    }
    await expect(fetchDesktopAgentHealth()).resolves.toMatchObject({
      running: true,
      healthy: true,
      status: 'healthy',
      mode: 'child',
      lastHeartbeatAt: null,
    })

    testWindow().electronAPI = {
      agent: {
        status: vi.fn().mockResolvedValue({
          running: false,
          healthy: false,
          localHealth: 'stopped',
          lastHeartbeatAt: '2026-12-28T00:00:00.000Z',
        }),
      },
    }
    await expect(fetchDesktopAgentHealth()).resolves.toMatchObject({
      running: false,
      healthy: false,
      status: 'stopped',
      lastHeartbeatAt: '2026-12-28T00:00:00.000Z',
    })

    testWindow().electronAPI = {
      agent: {
        status: vi.fn().mockRejectedValue(new Error('ipc failed')),
      },
    }
    await expect(fetchDesktopAgentHealth()).resolves.toBeNull()
  })
})
