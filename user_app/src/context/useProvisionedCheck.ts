import { useEffect, useState } from 'react'
import { credentialStorage } from '../services/credentialStorage'
import { verifyDeviceCredentials } from '../services/api'

export function useProvisionedCheck() {
  const [isProvisioned, setIsProvisioned] = useState(false)
  const [provisionedChecked, setProvisionedChecked] = useState(false)

  useEffect(() => {
    let mounted = true
    async function checkProvisioned(): Promise<void> {
      const provisioned = await credentialStorage.isProvisioned().catch(() => false)
      let valid = provisioned
      if (provisioned) {
        const [deviceId, apiKey] = await Promise.all([
          credentialStorage.getDeviceId(),
          credentialStorage.getApiKey(),
        ])
        if (deviceId && apiKey) {
          valid = await verifyDeviceCredentials(deviceId, apiKey)
          if (!valid) {
            await credentialStorage.clear().catch(() => {})
          }
        }
      }
      if (mounted) {
        setIsProvisioned(valid)
        setProvisionedChecked(true)
      }
    }
    void checkProvisioned()
    return () => {
      mounted = false
    }
  }, [])

  return { isProvisioned, setIsProvisioned, provisionedChecked }
}
