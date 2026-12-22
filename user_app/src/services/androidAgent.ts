import { Capacitor, type PluginListenerHandle } from '@capacitor/core'
import {
  HomepotAgent,
  type AndroidAgentStatus,
  type AndroidAppEventEntry,
  type AndroidAppUpdateCheck,
} from './homepotAgentPlugin'

export type {
  AndroidAgentStatus,
  AndroidAgentState,
  AndroidAppEventEntry,
  AndroidAppUpdateCheck,
} from './homepotAgentPlugin'

/** True only inside the native Capacitor Android shell. */
export function isAndroidNativeAgentAvailable(): boolean {
  return Capacitor.isNativePlatform() && Capacitor.getPlatform() === 'android'
}

export async function getAndroidAgentStatus(): Promise<AndroidAgentStatus | null> {
  if (!isAndroidNativeAgentAvailable()) return null
  return HomepotAgent.status()
}

export async function startAndroidAgent(): Promise<AndroidAgentStatus | null> {
  if (!isAndroidNativeAgentAvailable()) return null
  return HomepotAgent.start()
}

export async function stopAndroidAgent(): Promise<AndroidAgentStatus | null> {
  if (!isAndroidNativeAgentAvailable()) return null
  return HomepotAgent.stop()
}

export async function cleanupAndroidAgent(): Promise<AndroidAgentStatus | null> {
  if (!isAndroidNativeAgentAvailable()) return null
  return HomepotAgent.cleanup()
}

export async function checkAndroidAppUpdate(): Promise<AndroidAppUpdateCheck | null> {
  if (!isAndroidNativeAgentAvailable()) return null
  return HomepotAgent.checkAppUpdate()
}

export async function startAndroidAppUpdate(): Promise<boolean> {
  if (!isAndroidNativeAgentAvailable()) return false
  const result = await HomepotAgent.startAppUpdate()
  return Boolean(result?.started)
}

export async function getRecentAndroidLogs(
  limit = 15,
): Promise<AndroidAppEventEntry[]> {
  if (!isAndroidNativeAgentAvailable()) return []
  const result = await HomepotAgent.getRecentLogs({ limit })
  return Array.isArray(result?.logs) ? result.logs : []
}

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

export async function openAndroidBatteryOptimizationSettings(): Promise<boolean> {
  if (!isAndroidNativeAgentAvailable()) return false
  const result = await HomepotAgent.openBatteryOptimizationSettings()
  return Boolean(result?.opened)
}

export async function addAndroidAgentListener(
  eventName: string,
  callback: (data: AndroidAgentStatus | Record<string, unknown>) => void,
): Promise<PluginListenerHandle | null> {
  if (!isAndroidNativeAgentAvailable()) return null
  const handle = await HomepotAgent.addListener(eventName, callback)
  return handle ?? null
}
