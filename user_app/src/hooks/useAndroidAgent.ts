import { useCallback, useEffect, useState } from 'react'
import {
  addAndroidAgentListener,
  getAndroidAgentStatus,
  isAndroidNativeAgentAvailable,
  openAndroidBatteryOptimizationSettings,
  startAndroidAgent,
  stopAndroidAgent,
  type AndroidAgentStatus,
} from '../services/androidAgent'

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback
}

export function useAndroidAgent(pollMs = 5000) {
  const available = isAndroidNativeAgentAvailable()
  const [status, setStatus] = useState<AndroidAgentStatus | null>(null)
  const [loading, setLoading] = useState(available)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async (): Promise<AndroidAgentStatus | null> => {
    if (!available) return null
    try {
      const next = await getAndroidAgentStatus()
      if (next) {
        setStatus(next)
        setError(null)
      }
      return next
    } catch (err) {
      setError(errorMessage(err, 'Unable to read agent status'))
      return null
    } finally {
      setLoading(false)
    }
  }, [available])

  useEffect(() => {
    if (!available) return
    let cancelled = false
    let handle: { remove: () => Promise<void> } | null = null
    const initialTimer = window.setTimeout(() => {
      void refresh()
    }, 0)
    const timer = window.setInterval(() => {
      void refresh()
    }, pollMs)
    void addAndroidAgentListener('statusChanged', (data) => {
      if (cancelled) return
      const next = data as AndroidAgentStatus
      if (next && typeof next.state === 'string') {
        setStatus(next)
        setError(null)
        setLoading(false)
      }
    })
      .then((listener) => {
        if (!listener) return
        if (cancelled) {
          void listener.remove()
        } else {
          handle = listener
        }
      })
      .catch(() => {
        // Event listening is best-effort; polling still refreshes status.
      })
    return () => {
      cancelled = true
      window.clearTimeout(initialTimer)
      window.clearInterval(timer)
      if (handle) void handle.remove()
    }
  }, [available, pollMs, refresh])

  const start = useCallback(async (): Promise<AndroidAgentStatus | null> => {
    setBusy(true)
    try {
      const next = await startAndroidAgent()
      if (next) setStatus(next)
      setError(null)
      return next
    } catch (err) {
      const message = errorMessage(err, 'Unable to start embedded agent')
      setError(message)
      throw err
    } finally {
      setBusy(false)
    }
  }, [])

  const stop = useCallback(async (): Promise<AndroidAgentStatus | null> => {
    setBusy(true)
    try {
      const next = await stopAndroidAgent()
      if (next) setStatus(next)
      setError(null)
      return next
    } catch (err) {
      const message = errorMessage(err, 'Unable to stop embedded agent')
      setError(message)
      throw err
    } finally {
      setBusy(false)
    }
  }, [])

  const openBatterySettings = useCallback(async (): Promise<boolean> => {
    try {
      const opened = await openAndroidBatteryOptimizationSettings()
      if (!opened) {
        setError('Battery optimization settings are not available')
        return false
      }
      setError(null)
      return true
    } catch (err) {
      setError(errorMessage(err, 'Unable to open battery optimization settings'))
      return false
    }
  }, [])

  return {
    available,
    status,
    loading,
    busy,
    error,
    refresh,
    start,
    stop,
    openBatterySettings,
  }
}
