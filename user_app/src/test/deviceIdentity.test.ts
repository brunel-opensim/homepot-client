import { describe, it, expect, afterEach } from 'vitest'
import {
  androidVersionFromUserAgent,
  browserOSDetails,
  isAndroidAppShell,
  nativeOSDetails,
  osFamilyFromDetails,
} from '../utils/deviceIdentity'

const originalUserAgent = navigator.userAgent
const originalPlatform = navigator.platform
const originalUserAgentData = (navigator as unknown as { userAgentData?: unknown }).userAgentData

function setNavigator(userAgent: string, platform: string, userAgentData?: unknown) {
  Object.defineProperty(navigator, 'userAgent', { value: userAgent, configurable: true })
  Object.defineProperty(navigator, 'platform', { value: platform, configurable: true })
  if (userAgentData === undefined) {
    delete (navigator as { userAgentData?: unknown }).userAgentData
  } else {
    Object.defineProperty(navigator, 'userAgentData', { value: userAgentData, configurable: true })
  }
}

afterEach(() => {
  setNavigator(originalUserAgent, originalPlatform, originalUserAgentData)
})

describe('Android browser detection', () => {
  it('reads the Android version from the user agent', () => {
    expect(
      androidVersionFromUserAgent(
        'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36',
      ),
    ).toBe('14')
    expect(androidVersionFromUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64)')).toBeNull()
  })

  it('reports Android 14 even when navigator.platform looks like Linux', () => {
    setNavigator(
      'Mozilla/5.0 (Linux; Android 14; SM-T500) AppleWebKit/537.36 Chrome/120 Safari/537.36',
      'Linux armv8l',
    )
    expect(browserOSDetails()).toBe('Android 14')
    expect(osFamilyFromDetails(browserOSDetails())).toBe('android')
  })

  it('keeps a coarse Android label when the version is absent', () => {
    setNavigator('Mozilla/5.0 (Linux; Android) AppleWebKit/537.36', 'Linux armv8l')
    expect(browserOSDetails()).toBe('Android')
  })

  it('identifies the Android app shell from the user agent', () => {
    setNavigator(
      'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36',
      'Linux armv8l',
    )
    expect(isAndroidAppShell()).toBe(true)
    setNavigator('Mozilla/5.0 (Windows NT 10.0; Win64; x64)', 'Win32')
    expect(isAndroidAppShell()).toBe(false)
  })

  it('still uses Electron-style native details when supplied', () => {
    expect(nativeOSDetails('linux', '6.8.0')).toBe('Linux 6.8.0')
    expect(nativeOSDetails('android', '14')).toBe('Android 14')
  })
})
