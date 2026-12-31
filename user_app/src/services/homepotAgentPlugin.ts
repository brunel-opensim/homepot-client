import { registerPlugin, type PluginListenerHandle } from '@capacitor/core'

type AndroidAgentState =
  | 'stopped'
  | 'starting'
  | 'running'
  | 'reconnecting'
  | 'error'

export interface AndroidAgentStatus {
  state: AndroidAgentState | string
  running: boolean
  runtimeVersion: string
  osDetails: string
  lastHeartbeat: string | null
  lastBackendError: string | null
  localHealth: string
  backendReachability: string
  lastRuntimeError: string | null
  restartCount: number
  pushTokenPresent: boolean
  pushAvailable: boolean
  pushChannel: string
  pollingFallback: boolean
  batteryOptimizationIgnored: boolean
  provisioned: boolean
  deviceId: string | null
  siteId: string | null
  unpaired: boolean
  notificationPermission: boolean
  rollbackSupported?: boolean
}

export interface AndroidAppUpdateCheck {
  status: 'available' | 'up-to-date' | 'error' | string
  version?: string | null
  currentVersion?: string | null
  message?: string | null
}

export interface AndroidAppEventEntry {
  id: string
  timestamp: string
  level: string
  category: string
  message: string
}

interface AndroidAgentPlugin {
  start(): Promise<AndroidAgentStatus>
  stop(): Promise<AndroidAgentStatus>
  status(): Promise<AndroidAgentStatus>
  cleanup(): Promise<AndroidAgentStatus>
  checkAppUpdate(): Promise<AndroidAppUpdateCheck>
  startAppUpdate(): Promise<{ started: boolean; mode: string }>
  getRecentLogs(options: { limit: number }): Promise<{ logs: AndroidAppEventEntry[] }>
  recordAppEvent(options: {
    level?: string
    category?: string
    message: string
  }): Promise<{ recorded: boolean }>
  openBatteryOptimizationSettings(): Promise<{ opened: boolean }>
  openUnknownAppsSettings(): Promise<{ opened: boolean }>
  secureGet(options: { key: string }): Promise<{ value: string | null }>
  secureSetMany(options: { values: Record<string, string> }): Promise<void>
  secureRemove(options: { keys: string[] }): Promise<void>
  secureKeys(): Promise<{ keys: string[] }>
  addListener(
    eventName: string,
    listenerFunc: (data: AndroidAgentStatus | Record<string, unknown>) => void,
  ): Promise<PluginListenerHandle>
  removeAllListeners(): Promise<void>
}

/** Shared Capacitor proxy for the HomepotAgent native plugin. */
export const HomepotAgent = registerPlugin<AndroidAgentPlugin>('HomepotAgent')
