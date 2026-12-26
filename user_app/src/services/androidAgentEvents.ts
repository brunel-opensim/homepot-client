import type { PluginListenerHandle } from '@capacitor/core'
import {
  HomepotAgent,
  type AndroidAgentStatus,
} from './homepotAgentPlugin'
import { isAndroidNativeAgentAvailable } from './androidAgentAvailability'

export async function recordAndroidAppEvent(
  level: string,
  category: string,
  message: string,
): Promise<void> {
  if (!isAndroidNativeAgentAvailable()) return
  try {
    await HomepotAgent.recordAppEvent({ level, category, message })
  } catch {
    // Native event logging is best-effort and must never break the UI flow.
  }
}

export async function addAndroidAgentListener(
  eventName: string,
  callback: (data: AndroidAgentStatus | Record<string, unknown>) => void,
): Promise<PluginListenerHandle | null> {
  if (!isAndroidNativeAgentAvailable()) return null
  const handle = await HomepotAgent.addListener(eventName, callback)
  return handle ?? null
}
