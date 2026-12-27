import { normalizeOS } from './deviceOsCommon'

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

function isVersionString(value: string): boolean {
  return /^\d+(?:\.\d+)*$/.test(value)
}

function macOSDetails(release: string, productVersion?: string): string {
  const cleanVersion = (productVersion || '').trim()
  if (cleanVersion && isVersionString(cleanVersion)) {
    return `macOS ${cleanVersion}`
  }
  const major = parseInt(release.split('.')[0] || '0', 10)
  return darwinToMacOS(major)
}

// Build a human-readable, versioned OS details string from a native DNA
// payload (platform + kernel release). Returns a coarse family label when no
// version information is available. os_family() in the backend recognises
// both short tokens and versioned strings, so sending "Windows 11" is safe.
export function nativeOSDetails(
  platform: string,
  release: string,
  productVersion?: string,
): string {
  const p = platform.toLowerCase()
  const r = release || ''
  if (p.includes('darwin') || p.includes('mac')) {
    return macOSDetails(r, productVersion)
  }
  if (p.includes('win')) return windowsVersion(r)
  if (p.includes('linux')) return r ? `Linux ${r.split('-')[0]}` : 'Linux'
  if (p.includes('android')) return r ? `Android ${r}` : 'Android'
  return normalizeOS(platform) || platform || 'Unknown'
}
