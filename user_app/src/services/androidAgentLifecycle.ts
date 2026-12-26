import { HomepotAgent, type AndroidAgentStatus } from './homepotAgentPlugin'
import { isAndroidNativeAgentAvailable } from './androidAgentAvailability'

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
