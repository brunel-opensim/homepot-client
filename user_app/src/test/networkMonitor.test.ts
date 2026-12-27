import type { NetworkInterfaceInfo } from 'node:os'
import { describe, expect, it, vi, afterEach } from 'vitest'
import { networkFingerprint, startNetworkChangeWatcher } from '../../electron/networkMonitor'

afterEach(() => {
  vi.useRealTimers()
})

function iface(
  address: string,
  family: 'IPv4' | 'IPv6' = 'IPv4',
  internal = false,
): NetworkInterfaceInfo {
  return {
    address,
    netmask: '255.255.255.0',
    family,
    mac: '00:00:00:00:00:00',
    internal,
    cidr: `${address}/24`,
  } as NetworkInterfaceInfo
}

describe('networkMonitor', () => {
  it('fingerprints only non-internal addresses in stable order', () => {
    const a = networkFingerprint({
      en0: [iface('192.168.1.20')],
      lo0: [iface('127.0.0.1', 'IPv4', true)],
    })
    const b = networkFingerprint({
      lo0: [iface('127.0.0.1', 'IPv4', true)],
      en0: [iface('192.168.1.20')],
    })
    expect(a).toBe(b)
    expect(a).toContain('en0:IPv4:192.168.1.20')
    expect(a).not.toContain('127.0.0.1')
  })

  it('reports interface changes until stopped', () => {
    vi.useFakeTimers()
    let snapshot: Record<string, NetworkInterfaceInfo[]> = {
      en0: [iface('192.168.1.20')],
    }
    const onChange = vi.fn()
    const stop = startNetworkChangeWatcher(onChange, {
      intervalMs: 1000,
      readInterfaces: () => snapshot,
    })

    vi.advanceTimersByTime(2000)
    expect(onChange).not.toHaveBeenCalled()

    snapshot = { en0: [iface('10.0.0.50')] }
    vi.advanceTimersByTime(1000)
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange.mock.calls[0][0]).toContain('10.0.0.50')
    expect(onChange.mock.calls[0][1]).toContain('192.168.1.20')

    stop()
    snapshot = { en0: [iface('10.0.0.99')] }
    vi.advanceTimersByTime(5000)
    expect(onChange).toHaveBeenCalledTimes(1)
  })
})
