import {
  HomepotAgent,
  type AndroidAppEventEntry,
  type AndroidAppUpdateCheck,
} from './homepotAgentPlugin'
import { isAndroidNativeAgentAvailable } from './androidAgentAvailability'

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
