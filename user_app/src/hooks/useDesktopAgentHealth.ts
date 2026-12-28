import { useEffect, useState } from 'react'
import {
  fetchDesktopAgentHealth,
  hasDesktopAgentBridge,
  type DesktopAgentHealth,
} from '../services/agentLocalHealth'

/** Poll Electron local agent health every 5 seconds (desktop bridge only). */
export function useDesktopAgentHealth(): DesktopAgentHealth | null {
  const [health, setHealth] = useState<DesktopAgentHealth | null>(null)
  useEffect(() => {
    if (!hasDesktopAgentBridge()) return
    let active = true
    const refresh = async () => {
      const next = await fetchDesktopAgentHealth()
      if (active) setHealth(next)
    }
    void refresh()
    const timer = setInterval(refresh, 5000)
    return () => {
      active = false
      clearInterval(timer)
    }
  }, [])
  return health
}
