import { useCallback, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { credentialStorage } from '../services/credentialStorage'
import { addAndroidAgentListener } from '../services/androidAgentEvents'

export function useRemoteUnpair(setIsProvisioned: (value: boolean) => void) {
  const navigate = useNavigate()

  const clearAndRouteToSetup = useCallback(async () => {
    try {
      await credentialStorage.clear()
    } catch {
      /* ignore */
    }
    setIsProvisioned(false)
    navigate('/setup')
  }, [navigate, setIsProvisioned])

  // React to a remote unpair: the agent exited after the backend revoked its
  // credentials. Clear local credentials and route back to setup, mirroring
  // the local unpair flow.
  useEffect(() => {
    const api = (window as {
      electronAPI?: { device?: { onUnpaired?: (cb: () => void) => () => void } }
    }).electronAPI
    if (!api?.device?.onUnpaired) return
    const unsubscribe = api.device.onUnpaired(() => {
      void clearAndRouteToSetup()
    })
    return () => {
      unsubscribe?.()
    }
  }, [clearAndRouteToSetup])

  // Handle remote unpair emitted by the embedded Android runtime.
  useEffect(() => {
    let active = true
    let unsubscribe: (() => void) | null = null
    void addAndroidAgentListener('deviceUnpaired', () => {
      if (!active) return
      void clearAndRouteToSetup()
    })
      .then((handle) => {
        if (!handle) return
        if (active) {
          unsubscribe = () => { void handle.remove() }
        } else {
          void handle.remove()
        }
      })
      .catch(() => {
        // Remote unpair listener is best-effort.
      })
    return () => {
      active = false
      unsubscribe?.()
    }
  }, [clearAndRouteToSetup])
}
