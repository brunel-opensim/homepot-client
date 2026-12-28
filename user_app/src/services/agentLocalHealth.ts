/** Local desktop agent health exposed by Electron IPC (independent of backend). */
export interface DesktopAgentHealth {
  running: boolean
  healthy: boolean
  status: string
  mode: string
  lastHeartbeatAt: string | null
}

interface AgentStatusPayload {
  running?: boolean
  mode?: string
  localHealth?: string
  healthy?: boolean
  lastHeartbeatAt?: string | null
}

interface ElectronAgentStatusApi {
  agent?: {
    status?: () => Promise<AgentStatusPayload>
  }
}

function electronAgentApi(): ElectronAgentStatusApi | null {
  if (typeof window === 'undefined') return null
  return (window as unknown as { electronAPI?: ElectronAgentStatusApi }).electronAPI ?? null
}

/** Whether an Electron preload bridge exposes the desktop agent status IPC. */
export function hasDesktopAgentBridge(): boolean {
  return typeof electronAgentApi()?.agent?.status === 'function'
}

/**
 * Read local desktop agent health from Electron.
 *
 * Returns `null` in browser/Android contexts without the Electron bridge or
 * when the IPC query fails; the caller then falls back to backend-only status.
 */
export async function fetchDesktopAgentHealth(): Promise<DesktopAgentHealth | null> {
  const status = electronAgentApi()?.agent?.status
  if (typeof status !== 'function') return null
  try {
    const payload = await status()
    const running = Boolean(payload?.running)
    const statusText =
      typeof payload?.localHealth === 'string' && payload.localHealth
        ? payload.localHealth
        : running
          ? 'healthy'
          : 'stopped'
    return {
      running,
      healthy: typeof payload?.healthy === 'boolean' ? payload.healthy : running,
      status: statusText,
      mode: typeof payload?.mode === 'string' ? payload.mode : 'child',
      lastHeartbeatAt:
        typeof payload?.lastHeartbeatAt === 'string' ? payload.lastHeartbeatAt : null,
    }
  } catch {
    return null
  }
}
