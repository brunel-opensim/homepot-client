import type { SetupState } from './AppContext'

export function initialSetupState(): SetupState {
  // Pre-fill Setup wizard fields from scripts/start-userapp.sh args.
  const prefill =
    (window as {
      electronAPI?: {
        app?: {
          prefill?: {
            siteId?: string
            bootstrapKey?: string
            deviceName?: string
            deviceType?: string
            osDetails?: string
          }
        }
      }
    }).electronAPI?.app?.prefill
  return {
    siteId: prefill?.siteId || '',
    deviceName: prefill?.deviceName || '',
    deviceType: prefill?.deviceType || '',
    deviceOs: prefill?.osDetails || 'auto',
    bootstrapKey: prefill?.bootstrapKey || '',
    backendUrl: '',
  }
}
