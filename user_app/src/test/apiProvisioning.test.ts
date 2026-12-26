import { describe, it, expect, beforeEach } from 'vitest'
import {
  fetchPermissions,
  updatePermissions,
  bootstrapProvision,
  verifyBootstrapCredentials,
  claimDevice,
  unpairDevice,
  verifyDeviceCredentials,
} from '../services/api'
import { API_KEY, DEVICE_ID, mockFetch, notFound, ok, serverError } from './apiTestHelpers'

beforeEach(() => {
  mockFetch.mockReset()
})

describe('fetchPermissions', () => {
  it('returns permissions and capabilities from nested data field', async () => {
    const resp = { status: 'success', data: { permissions: { root_access: true }, capabilities: { root_access: true } } }
    mockFetch.mockResolvedValueOnce(ok(resp))
    const result = await fetchPermissions(DEVICE_ID, API_KEY)
    expect(result.permissions.root_access).toBe(true)
    expect(result.capabilities.root_access).toBe(true)
  })
})

describe('updatePermissions', () => {
  it('sends PATCH with permissions wrapped in body', async () => {
    mockFetch.mockResolvedValueOnce(ok({}))
    await updatePermissions(DEVICE_ID, API_KEY, { root_access: true })
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining(`/devices/device/${DEVICE_ID}/permissions`),
      expect.objectContaining({
        method: 'PATCH',
        headers: expect.objectContaining({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ permissions: { root_access: true } }),
      }),
    )
  })

  it('throws on error', async () => {
    mockFetch.mockResolvedValueOnce(serverError('Update failed'))
    await expect(updatePermissions(DEVICE_ID, API_KEY, {})).rejects.toThrow('Update failed')
  })
})

describe('bootstrapProvision', () => {
  it('POSTs provision request and returns data', async () => {
    const resp = { data: { device_id: 'd1', api_key: 'k1', site_id: 's1' } }
    mockFetch.mockResolvedValueOnce(ok(resp))
    const result = await bootstrapProvision({
      site_id: 's1',
      device_name: 'Test',
      device_type: 'pos_terminal',
      os_details: 'linux',
      bootstrap_key: 'bk-123',
    })
    expect(result.device_id).toBe('d1')
    expect(result.api_key).toBe('k1')
  })
})

describe('verifyBootstrapCredentials', () => {
  it('POSTs the Site ID/key pair and returns the generic result', async () => {
    mockFetch.mockResolvedValueOnce(ok({ data: { verified: true } }))
    await expect(verifyBootstrapCredentials({
      site_id: 'site-001',
      bootstrap_key: 'bk-123',
    })).resolves.toEqual({ verified: true })
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining('/devices/verify-bootstrap'),
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ site_id: 'site-001', bootstrap_key: 'bk-123' }),
      }),
    )
  })

  it('throws when verification is unavailable', async () => {
    mockFetch.mockResolvedValueOnce(serverError('Unavailable'))
    await expect(verifyBootstrapCredentials({
      site_id: 'site-001',
      bootstrap_key: 'bk-123',
    })).rejects.toThrow('Unavailable')
  })
})

describe('claimDevice', () => {
  it('POSTs claim request and returns flat result', async () => {
    const resp = { status: 'success', device_id: 'd2', api_key: 'k2', site_id: 's2', epoch_id: 'e2' }
    mockFetch.mockResolvedValueOnce(ok(resp))
    const result = await claimDevice({
      intent_id: 'intent-1',
      claim_token: 'token-1',
      device_name: 'Test',
      device_type: 'pos_terminal',
      os_details: 'linux',
    })
    expect(result.device_id).toBe('d2')
    expect(result.api_key).toBe('k2')
    expect(result.site_id).toBe('s2')
  })
})

describe('unpairDevice', () => {
  it('sends POST and returns a confirmed ack on 200', async () => {
    mockFetch.mockResolvedValueOnce(
      ok({
        status: 'success',
        message: 'ok',
        device_id: DEVICE_ID,
        lifecycle_state: 'unpaired',
        connectivity_state: 'offline',
        disconnected_at: '2026-08-03T12:34:56.000Z',
        confirmed: true,
      }),
    )
    const ack = await unpairDevice(DEVICE_ID, API_KEY)
    expect(ack.confirmed).toBe(true)
    expect(ack.lifecycle_state).toBe('unpaired')
    expect(ack.connectivity_state).toBe('offline')
  })

  it('does not confirm when the response lacks an unpaired lifecycle', async () => {
    mockFetch.mockResolvedValueOnce(ok({}))
    const ack = await unpairDevice(DEVICE_ID, API_KEY)
    expect(ack.confirmed).toBe(false)
  })

  it('sends POST with reason and idempotency key', async () => {
    mockFetch.mockResolvedValueOnce(
      ok({
        status: 'success',
        message: 'ok',
        device_id: DEVICE_ID,
        lifecycle_state: 'unpaired',
        connectivity_state: 'offline',
      }),
    )
    await unpairDevice(DEVICE_ID, API_KEY, {
      reason: 'Upgrade',
      idempotencyKey: 'unpair-x',
    })
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining(`/devices/device/${DEVICE_ID}/unpair`),
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ reason: 'Upgrade', idempotency_key: 'unpair-x' }),
      }),
    )
  })

  it('succeeds on 404 (device already unpaired)', async () => {
    mockFetch.mockResolvedValueOnce(notFound('Device not found'))
    const ack = await unpairDevice(DEVICE_ID, API_KEY)
    expect(ack.confirmed).toBe(true)
  })

  it('throws on 500', async () => {
    mockFetch.mockResolvedValueOnce(serverError('Server error'))
    await expect(unpairDevice(DEVICE_ID, API_KEY)).rejects.toThrow('Server error')
  })
})

describe('verifyDeviceCredentials', () => {
  it('returns true when credentials are accepted', async () => {
    mockFetch.mockResolvedValueOnce(
      ok({ data: { permissions: { root_access: true }, capabilities: { root_access: true } } }),
    )
    await expect(verifyDeviceCredentials(DEVICE_ID, API_KEY)).resolves.toBe(true)
  })

  it('returns false on 401 (invalid device ID)', async () => {
    mockFetch.mockResolvedValueOnce(
      Promise.resolve(new Response(JSON.stringify({ detail: 'Invalid Device ID' }), { status: 401 })),
    )
    await expect(verifyDeviceCredentials(DEVICE_ID, API_KEY)).resolves.toBe(false)
  })

  it('returns false on 401 (invalid API key)', async () => {
    mockFetch.mockResolvedValueOnce(
      Promise.resolve(new Response(JSON.stringify({ detail: 'Invalid API Key' }), { status: 401 })),
    )
    await expect(verifyDeviceCredentials(DEVICE_ID, API_KEY)).resolves.toBe(false)
  })

  it('returns false on 403 (unpaired device)', async () => {
    mockFetch.mockResolvedValueOnce(
      Promise.resolve(
        new Response(
          JSON.stringify({
            detail:
              "Device lifecycle state is 'unpaired'; only 'active' or 'pending' devices may authenticate",
          }),
          { status: 403 },
        ),
      ),
    )
    await expect(verifyDeviceCredentials(DEVICE_ID, API_KEY)).resolves.toBe(false)
  })

  it('returns true on 423 (suspended device, creds still valid)', async () => {
    mockFetch.mockResolvedValueOnce(
      Promise.resolve(new Response(JSON.stringify({ detail: 'Device is suspended; resume the device to restore access' }), { status: 423 })),
    )
    await expect(verifyDeviceCredentials(DEVICE_ID, API_KEY)).resolves.toBe(true)
  })

  it('returns false on 404 (device no longer on backend)', async () => {
    mockFetch.mockResolvedValueOnce(
      Promise.resolve(
        new Response(JSON.stringify({ detail: `Device '${DEVICE_ID}' not found` }), { status: 404 }),
      ),
    )
    await expect(verifyDeviceCredentials(DEVICE_ID, API_KEY)).resolves.toBe(false)
  })

  it('returns true on network error (do not clear creds offline)', async () => {
    mockFetch.mockRejectedValueOnce(new Error('Network error'))
    await expect(verifyDeviceCredentials(DEVICE_ID, API_KEY)).resolves.toBe(true)
  })
})
