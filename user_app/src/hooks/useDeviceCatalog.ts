import { useEffect, useState } from 'react'
import { fetchDeviceCatalog, type DeviceCatalog } from '../services/api'

/** Load the device taxonomy catalog once; returns null until it arrives. */
export default function useDeviceCatalog(): DeviceCatalog | null {
  const [catalog, setCatalog] = useState<DeviceCatalog | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchDeviceCatalog()
      .then((data) => {
        if (!cancelled) setCatalog(data)
      })
      .catch(() => {
        // Callers fall back to their local role list when the catalog is unavailable.
      })
    return () => {
      cancelled = true
    }
  }, [])

  return catalog
}
