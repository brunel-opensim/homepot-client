import { Capacitor } from '@capacitor/core'

/** True only inside the native Capacitor Android shell. */
export function isAndroidNativeAgentAvailable(): boolean {
  return Capacitor.isNativePlatform() && Capacitor.getPlatform() === 'android'
}
