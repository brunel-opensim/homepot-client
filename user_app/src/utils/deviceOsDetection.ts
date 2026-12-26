import { normalizeOS } from './deviceOsCommon'
import { osFamilyFromDetails } from './deviceOsFamily'

// Extract the Android marketing version from a browser user-agent string,
// e.g. "... Android 14; Pixel 8 ..." -> "14".
export function androidVersionFromUserAgent(userAgent: string): string | null {
  const match = userAgent.match(/Android\s+(\d+(?:\.\d+)*)/i)
  return match ? match[1] : null
}

// Browser/Capacitor fallback used when the Electron native bridge is absent.
// Android is checked first so the version can be read from the user agent and
// the backend can classify the device as Android instead of the Linux kernel
// string WebView sometimes exposes.
export function browserOSDetails(): string {
  const ua = typeof navigator !== 'undefined' ? navigator.userAgent || '' : ''
  if (/android/i.test(ua)) {
    const version = androidVersionFromUserAgent(ua)
    return version ? `Android ${version}` : 'Android'
  }
  if (/iphone|ipad|ipod/i.test(ua)) return 'iOS'
  const uaData = (navigator as unknown as { userAgentData?: { platform?: string } }).userAgentData
  if (uaData?.platform) {
    const detected = normalizeOS(uaData.platform)
    if (detected) return detected
  }
  const platform = typeof navigator !== 'undefined' ? (navigator.platform || '').toLowerCase() : ''
  const detected = normalizeOS(platform)
  if (detected) return detected
  if (ua.toLowerCase().includes('cros')) return 'Linux'
  return 'web'
}

// True when the bundled React UI is running inside the Android app shell (or
// an Android browser). Used to show Android runtime/browser guidance instead
// of implying a local desktop simulator can be started from the app.
export function isAndroidAppShell(): boolean {
  return osFamilyFromDetails(browserOSDetails()) === 'android'
}
