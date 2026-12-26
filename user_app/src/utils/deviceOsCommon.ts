export function normalizeOS(platform: string): string | null {
  const value = platform.toLowerCase()
  if (value.includes('android')) return 'Android'
  if (value.includes('iphone') || value.includes('ipad') || value.includes('ios')) return 'iOS'
  if (value.includes('darwin') || value.includes('mac')) return 'macOS'
  if (value.includes('win')) return 'Windows'
  if (value.includes('linux')) return 'Linux'
  return null
}
