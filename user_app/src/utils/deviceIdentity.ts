// Shared device-identity helpers used across the setup wizard, the claim
// flow, and the device-info view. Kept in one place so the OS-detection and
// type-formatting rules never drift between screens.

export function formatDeviceType(v: string) {
  return v.replace('_', ' ').replace(/\b\w/g, c => c.toUpperCase())
}

function normalizeOS(platform: string): string | null {
  const value = platform.toLowerCase()
  if (value.includes('android')) return 'Android'
  if (value.includes('iphone') || value.includes('ipad') || value.includes('ios')) return 'iOS'
  if (value.includes('darwin') || value.includes('mac')) return 'macOS'
  if (value.includes('win')) return 'Windows'
  if (value.includes('linux')) return 'Linux'
  return null
}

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

// Map a Darwin kernel version to a macOS marketing version.
// Darwin 10 -> macOS 10.6 (Snow Leopard) ... Darwin 19 -> macOS 10.15 (Catalina),
// Darwin 20 -> macOS 11 (Big Sur), 21 -> 12, ... 24 -> 15 (Sequoia).
function darwinToMacOS(darwinMajor: number): string {
  if (darwinMajor >= 20) return `macOS ${darwinMajor - 9}`
  if (darwinMajor > 0) return `macOS 10.${darwinMajor - 4}`
  return 'macOS'
}

const WINDOWS_KERNEL_VERSIONS: Record<string, string> = {
  '6.2': 'Windows 8',
  '6.3': 'Windows 8.1',
  '6.0': 'Windows Vista',
  '6.1': 'Windows 7',
}

// Windows kernel version: 6.1 = Win 7, 6.2 = Win 8, 6.3 = Win 8.1,
// 10.0.x = Win 10 (build < 22000) or Win 11 (build >= 22000).
function windowsVersion(release: string): string {
  const match = release.match(/^(\d+)\.(\d+)\.?(\d*)/)
  if (!match) return 'Windows'
  const major = parseInt(match[1], 10)
  const minor = parseInt(match[2], 10)
  if (major === 10 && minor === 0) {
    const build = match[3] ? parseInt(match[3], 10) : 0
    return build >= 22000 ? 'Windows 11' : 'Windows 10'
  }
  if (major === 5) return 'Windows XP'
  return WINDOWS_KERNEL_VERSIONS[`${major}.${minor}`] || 'Windows'
}

// Build a human-readable, versioned OS details string from a native DNA
// payload (platform + kernel release). Returns a coarse family label when no
// version information is available. os_family() in the backend recognises
// both short tokens and versioned strings, so sending "Windows 11" is safe.
export function nativeOSDetails(platform: string, release: string): string {
  const p = platform.toLowerCase()
  const r = release || ''
  if (p.includes('darwin') || p.includes('mac')) {
    const major = parseInt(r.split('.')[0] || '0', 10)
    return darwinToMacOS(major)
  }
  if (p.includes('win')) return windowsVersion(r)
  if (p.includes('linux')) return r ? `Linux ${r.split('-')[0]}` : 'Linux'
  if (p.includes('android')) return r ? `Android ${r}` : 'Android'
  return normalizeOS(platform) || platform || 'Unknown'
}

// Map a versioned OS details string ("Windows 11", "macOS 14", "Linux 6.8")
// to the canonical family key used by the device-catalog endpoint.
export function osFamilyFromDetails(osDetails: string | null | undefined): string | null {
  const v = (osDetails || '').toLowerCase()
  if (v.includes('win')) return 'windows'
  if (v.includes('android')) return 'android'
  if (v.includes('ios') || v.includes('ipad') || v.includes('iphone')) return 'ios'
  if (v.includes('mac') || v.includes('darwin')) return 'macos'
  if (v.includes('linux')) return 'linux'
  return null
}
