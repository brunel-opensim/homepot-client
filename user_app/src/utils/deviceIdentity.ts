// Shared device-identity helpers used across the setup wizard, the claim
// flow, and the device-info view. Kept in one place so the OS-detection and
// type-formatting rules never drift between screens.

export function formatDeviceType(v: string) {
  return v.replace('_', ' ').replace(/\b\w/g, c => c.toUpperCase())
}

export function normalizeOS(platform: string): string | null {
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
// an Android browser). Used to explain that the shell has no on-device agent
// yet instead of implying a local simulator can be started from the app.
export function isAndroidAppShell(): boolean {
  return osFamilyFromDetails(browserOSDetails()) === 'android'
}

// Map a Darwin kernel version to a macOS marketing version.
// Darwin 10 -> macOS 10.6 (Snow Leopard) ... Darwin 19 -> macOS 10.15 (Catalina),
// Darwin 20 -> macOS 11 (Big Sur), 21 -> 12, ... 24 -> 15 (Sequoia).
function darwinToMacOS(darwinMajor: number): string {
  if (darwinMajor >= 20) return `macOS ${darwinMajor - 9}`
  if (darwinMajor === 19) return 'macOS 10.15'
  if (darwinMajor === 18) return 'macOS 10.14'
  if (darwinMajor === 17) return 'macOS 10.13'
  if (darwinMajor === 16) return 'macOS 10.12'
  if (darwinMajor === 15) return 'macOS 10.11'
  if (darwinMajor === 14) return 'macOS 10.10'
  if (darwinMajor === 13) return 'macOS 10.9'
  if (darwinMajor === 12) return 'macOS 10.8'
  if (darwinMajor === 11) return 'macOS 10.7'
  if (darwinMajor === 10) return 'macOS 10.6'
  return darwinMajor > 0 ? `macOS 10.${darwinMajor - 4}` : 'macOS'
}

// Build a human-readable, versioned OS details string from a native DNA
// payload (platform + kernel release). Returns a coarse family label when no
// version information is available. os_family() in the backend recognises
// both short tokens and versioned strings, so sending "Windows 11" is safe.
export function nativeOSDetails(platform: string, release: string): string {
  const p = platform.toLowerCase()
  const r = release || ''
  if (p.includes('win')) {
    // Windows kernel version: 6.1 = Win 7, 6.2 = Win 8, 6.3 = Win 8.1,
    // 10.0.x = Win 10 (build < 22000) or Win 11 (build >= 22000).
    const winMatch = r.match(/^(\d+)\.(\d+)\.?(\d*)/)
    if (winMatch) {
      const major = parseInt(winMatch[1], 10)
      const minor = parseInt(winMatch[2], 10)
      const build = winMatch[3] ? parseInt(winMatch[3], 10) : 0
      if (major === 10 && minor === 0) {
        if (build >= 22000) return 'Windows 11'
        if (build > 0) return 'Windows 10'
        return 'Windows 10' // 10.0 with no build → assume Win 10
      }
      if (major === 6 && minor === 3) return 'Windows 8.1'
      if (major === 6 && minor === 2) return 'Windows 8'
      if (major === 6 && minor === 1) return 'Windows 7'
      if (major === 6 && minor === 0) return 'Windows Vista'
      if (major === 5) return 'Windows XP'
    }
    return 'Windows'
  }
  if (p.includes('darwin') || p.includes('mac')) {
    const major = parseInt(r.split('.')[0] || '0', 10)
    return darwinToMacOS(major)
  }
  if (p.includes('linux')) {
    return r ? `Linux ${r.split('-')[0]}` : 'Linux'
  }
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
