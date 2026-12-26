import { contextBridge, ipcRenderer } from 'electron'
import type { UpdateStatePayload } from '../src/types/update'
import type { ElectronAPI } from './preloadTypes'

export type { ElectronAPI } from './preloadTypes'

// Pre-fill values passed by scripts/start-userapp.sh via env (--site-id,
// --bootstrap-key, --device-name, --device-type, --os-details). Exposed
// synchronously so the Setup wizard can initialise its fields without a race.
const prefill = {
  siteId: process.env.HOMEPOT_PREFILL_SITE_ID || '',
  bootstrapKey: process.env.HOMEPOT_PREFILL_BOOTSTRAP_KEY || '',
  deviceName: process.env.HOMEPOT_PREFILL_DEVICE_NAME || '',
  deviceType: process.env.HOMEPOT_PREFILL_DEVICE_TYPE || '',
  osDetails: process.env.HOMEPOT_PREFILL_OS_DETAILS || '',
}

const electronAPI: ElectronAPI = {
  credentials: {
    save: (data: Record<string, string>) => ipcRenderer.invoke('credentials:save', data),
    getAll: () => ipcRenderer.invoke('credentials:getAll'),
    get: (key: string) => ipcRenderer.invoke('credentials:get', key),
    clear: () => ipcRenderer.invoke('credentials:clear'),
    isProvisioned: () => ipcRenderer.invoke('credentials:isProvisioned'),
  },
  device: {
    identity: () => ipcRenderer.invoke('device:identity'),
    dna: () => ipcRenderer.invoke('device:dna'),
    onUnpaired: (callback: () => void) => {
      const listener = () => callback()
      ipcRenderer.on('device:unpaired', listener)
      return () => ipcRenderer.removeListener('device:unpaired', listener)
    },
  },
  app: {
    getVersion: () => ipcRenderer.invoke('app:getVersion'),
    getRecentLogs: (limit = 15) => ipcRenderer.invoke('app:getRecentLogs', limit),
    checkForUpdates: () => ipcRenderer.invoke('app:checkForUpdates'),
    updateNow: () => ipcRenderer.invoke('app:updateNow'),
    getUpdateState: () => ipcRenderer.invoke('app:getUpdateState'),
    getLoginItemSettings: () => ipcRenderer.invoke('app:getLoginItemSettings'),
    setLoginItemSettings: (openAtLogin: boolean) => ipcRenderer.invoke('app:setLoginItemSettings', openAtLogin),
    onNavigate: (callback: (path: string) => void) => {
      const listener = (_event: Electron.IpcRendererEvent, path: string) => callback(path)
      ipcRenderer.on('app:navigate', listener)
      return () => {
        ipcRenderer.removeListener('app:navigate', listener)
      }
    },
    prefill,
  },
  updates: {
    onStatus: (callback: (payload: UpdateStatePayload) => void) => {
      const listener = (_event: Electron.IpcRendererEvent, payload: UpdateStatePayload) =>
        callback(payload)
      ipcRenderer.on('app:update:status', listener)
      return () => {
        ipcRenderer.removeListener('app:update:status', listener)
      }
    },
  },
  emulator: {
    start: (config: {
      emulatorType: string
      backendUrl: string
      siteId: string
      bootstrapKey: string
      deviceName: string
      mockMac?: string
      mockIp?: string
      mockHostname?: string
    }) => ipcRenderer.invoke('emulator:start', config),
    stop: () => ipcRenderer.invoke('emulator:stop'),
    status: () => ipcRenderer.invoke('emulator:status'),
    cleanup: () => ipcRenderer.invoke('emulator:cleanup'),
  },
  agent: {
    start: () => ipcRenderer.invoke('agent:start'),
    status: () => ipcRenderer.invoke('agent:status'),
    stop: () => ipcRenderer.invoke('agent:stop'),
    cleanup: () => ipcRenderer.invoke('agent:cleanup'),
  },
  elevation: {
    supported: () => ipcRenderer.invoke('elevation:supported'),
    status: () => ipcRenderer.invoke('elevation:status'),
    install: () => ipcRenderer.invoke('elevation:install'),
    deprovision: () => ipcRenderer.invoke('elevation:deprovision'),
  },
}

contextBridge.exposeInMainWorld('electronAPI', electronAPI)
