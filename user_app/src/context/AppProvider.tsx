import { useState } from 'react'
import type { ReactNode } from 'react'
import { AppContext } from './AppContext'
import type { AppContextType, DeviceInfo, SetupState } from './AppContext'
import { initialSetupState } from './appPrefill'
import { useProvisionedCheck } from './useProvisionedCheck'
import { useRemoteUnpair } from './useRemoteUnpair'

export function AppProvider({ children }: { children: ReactNode }) {
  const { isProvisioned, setIsProvisioned, provisionedChecked } = useProvisionedCheck()
  useRemoteUnpair(setIsProvisioned)
  const [deviceInfo, setDeviceInfo] = useState<DeviceInfo | null>(null)
  const [setupState, setSetupState] = useState<SetupState>(initialSetupState)
  const [useEmulator, setUseEmulator] = useState<boolean | null>(null)
  const [emulatorType, setEmulatorType] = useState('linux_pos')
  const [isEmulatorRunning, setIsEmulatorRunning] = useState(false)

  const value: AppContextType = {
    deviceInfo, setDeviceInfo,
    isProvisioned, setIsProvisioned,
    provisionedChecked,
    setupState, setSetupState,
    useEmulator, setUseEmulator,
    emulatorType, setEmulatorType,
    isEmulatorRunning, setIsEmulatorRunning,
  }

  return (
    <AppContext.Provider value={value}>
      {children}
    </AppContext.Provider>
  )
}
