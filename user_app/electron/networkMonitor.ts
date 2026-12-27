import os from 'node:os'

interface NetworkChangeWatcherOptions {
  /** Poll interval; defaults to 15 seconds. */
  intervalMs?: number
  /** Injectable interface snapshot reader for tests. */
  readInterfaces?: () => NodeJS.Dict<os.NetworkInterfaceInfo[]>
}

/**
 * Build a stable fingerprint of the host's non-internal network addresses.
 *
 * A change in addresses (Wi-Fi to Ethernet, DHCP renewal, VPN up/down,
 * wake from sleep) changes this string. Loopback and internal adapter
 * addresses are ignored so local-only churn does not trigger wake-ups.
 */
export function networkFingerprint(
  interfaces: NodeJS.Dict<os.NetworkInterfaceInfo[]> = os.networkInterfaces(),
): string {
  const entries: string[] = []
  for (const [name, addresses] of Object.entries(interfaces)) {
    if (!addresses) continue
    for (const address of addresses) {
      if (address.internal) continue
      entries.push(`${name}:${address.family}:${address.address}`)
    }
  }
  return entries.sort().join('|')
}

/**
 * Poll network interfaces and invoke ``onChange`` when the snapshot changes.
 * Returns a stop function. The timer is unref'd so it cannot keep a test or
 * exiting process alive by itself.
 */
export function startNetworkChangeWatcher(
  onChange: (next: string, previous: string) => void,
  options: NetworkChangeWatcherOptions = {},
): () => void {
  const readInterfaces = options.readInterfaces ?? os.networkInterfaces
  const intervalMs = options.intervalMs ?? 15_000
  let previous = networkFingerprint(readInterfaces())
  const timer = setInterval(() => {
    const next = networkFingerprint(readInterfaces())
    if (next === previous) return
    const last = previous
    previous = next
    onChange(next, last)
  }, intervalMs)
  timer.unref?.()
  return () => clearInterval(timer)
}
