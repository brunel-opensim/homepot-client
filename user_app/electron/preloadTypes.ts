import type { UpdateCheckResult, UpdateStatePayload } from '../src/types/update'

export interface ElectronAPI {
  credentials: {
    save(data: Record<string, string>): Promise<boolean>
    getAll(): Promise<Record<string, string>>
    get(key: string): Promise<string | null>
    clear(): Promise<boolean>
    isProvisioned(): Promise<boolean>
  }
  device: {
    identity(): Promise<{ deviceId: string; machineId: string }>
    dna(): Promise<{
      hostname: string
      platform: string
      release: string
      mac: string
      ip: string
      productVersion?: string
    }>
    onUnpaired(callback: () => void): () => void
  }
  app: {
    getVersion(): Promise<string>
    getRecentLogs(limit?: number): Promise<Array<{
      id: string
      timestamp: string
      level: 'info' | 'warning' | 'error'
      category: string
      message: string
    }>>
    checkForUpdates(): Promise<UpdateCheckResult>
    updateNow(): Promise<{
      status: 'checking' | 'downloading' | 'updating' | 'downloaded' | 'disabled' | 'error'
      message?: string
      version?: string
      detail?: string
    }>
    getUpdateState(): Promise<UpdateStatePayload>
    getLoginItemSettings(): Promise<{ enabled: boolean; supported: boolean }>
    setLoginItemSettings(openAtLogin: boolean): Promise<{ enabled: boolean; ok: boolean }>
    onNavigate(callback: (path: string) => void): () => void
    prefill: {
      siteId: string
      bootstrapKey: string
      deviceName: string
      deviceType: string
      osDetails: string
    }
  }
  updates: {
    onStatus(callback: (payload: UpdateStatePayload) => void): () => void
  }
  emulator: {
    start(config: {
      emulatorType: string
      backendUrl: string
      siteId: string
      bootstrapKey: string
      deviceName: string
      mockMac?: string
      mockIp?: string
      mockHostname?: string
    }): Promise<{ deviceId: string; apiKey: string }>
    stop(): Promise<boolean>
    status(): Promise<{ running: boolean; pid: number | null; deviceId: string | null }>
    cleanup(): Promise<boolean>
  }
  agent: {
    start(): Promise<{ started: boolean }>
    status(): Promise<{
      running: boolean
      pid: number | null
      mode?: 'service' | 'child'
      localHealth?: string
      healthy?: boolean
      lastHeartbeatAt?: string | null
    }>
    stop(): Promise<boolean>
    cleanup(): Promise<number>
  }
  elevation: {
    supported(): Promise<boolean>
    status(): Promise<{
      supported: boolean
      installed: boolean
      provisioned: boolean
      ops: string[]
    }>
    install(): Promise<{ installed: boolean; reason: string | null }>
    deprovision(): Promise<{ deprovisioned: boolean; reason: string | null }>
  }
}
