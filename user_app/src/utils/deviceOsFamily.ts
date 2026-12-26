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
