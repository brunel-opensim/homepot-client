import { describe, it, expect, beforeEach } from 'vitest'
import {
  fetchDevice,
  fetchDeviceStatus,
  fetchDeviceMetrics,
  fetchDeviceLogs,
  fetchDeviceMetricsHistory,
  fetchDeviceAuditEvents,
  fetchDeviceJobHistory,
} from '../services/api'
import { API_KEY, DEVICE_ID, mockFetch, notFound, ok, serverError } from './apiTestHelpers'

beforeEach(() => {
  mockFetch.mockReset()
})

describe('fetchDevice', () => {
  it('returns device record on success', async () => {
    const device = { device_id: DEVICE_ID, name: 'Test', lifecycle_state: 'active' }
    mockFetch.mockResolvedValueOnce(ok(device))
    const result = await fetchDevice(DEVICE_ID, API_KEY)
    expect(result.device_id).toBe(DEVICE_ID)
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining(`/devices/device/${DEVICE_ID}`),
      expect.objectContaining({
        headers: { 'X-Device-ID': DEVICE_ID, 'X-API-Key': API_KEY },
      }),
    )
  })

  it('throws on 404', async () => {
    mockFetch.mockResolvedValueOnce(notFound('Device not found'))
    await expect(fetchDevice(DEVICE_ID, API_KEY)).rejects.toThrow('Device not found')
  })

  it('throws on 500', async () => {
    mockFetch.mockResolvedValueOnce(serverError('Server error'))
    await expect(fetchDevice(DEVICE_ID, API_KEY)).rejects.toThrow('Server error')
  })
})

describe('fetchDeviceStatus', () => {
  it('returns status from nested data field', async () => {
    const status = { lifecycle_state: 'active', connectivity_state: 'online', health_state: 'good', last_heartbeat_at: null }
    mockFetch.mockResolvedValueOnce(ok({ data: status }))
    const result = await fetchDeviceStatus(DEVICE_ID, API_KEY)
    expect(result.lifecycle_state).toBe('active')
    expect(result.connectivity_state).toBe('online')
  })

  it('throws on error', async () => {
    mockFetch.mockResolvedValueOnce(notFound('Device not found'))
    await expect(fetchDeviceStatus(DEVICE_ID, API_KEY)).rejects.toThrow('Device not found')
  })
})

describe('fetchDeviceMetrics', () => {
  it('returns metrics from nested data field', async () => {
    const metrics = { cpu_percent: 42, memory_percent: 61, disk_percent: 28, network_latency_ms: 12.5, uptime_seconds: 3725, timestamp: '2026-08-03T12:00:00.000Z' }
    mockFetch.mockResolvedValueOnce(ok({ data: metrics }))
    const result = await fetchDeviceMetrics(DEVICE_ID, API_KEY)
    expect(result.cpu_percent).toBe(42)
    expect(result.memory_percent).toBe(61)
    expect(result.disk_percent).toBe(28)
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining(`/agent/${DEVICE_ID}/metrics`),
      expect.objectContaining({
        headers: { 'X-Device-ID': DEVICE_ID, 'X-API-Key': API_KEY },
      }),
    )
  })

  it('throws on error', async () => {
    mockFetch.mockResolvedValueOnce(serverError('Server error'))
    await expect(fetchDeviceMetrics(DEVICE_ID, API_KEY)).rejects.toThrow('Server error')
  })
})

describe('fetchDeviceLogs', () => {
  it('returns logs from nested data field', async () => {
    const logs = [{ id: 1, timestamp: '2026-08-03T10:00:00.000Z', category: 'network', severity: 'warning', error_code: null, error_message: 'WAN link flapping detected', resolved: false }]
    mockFetch.mockResolvedValueOnce(ok({ data: logs }))
    const result = await fetchDeviceLogs(DEVICE_ID, API_KEY)
    expect(result).toHaveLength(1)
    expect(result[0].error_message).toBe('WAN link flapping detected')
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining(`/agent/${DEVICE_ID}/logs`),
      expect.objectContaining({
        headers: { 'X-Device-ID': DEVICE_ID, 'X-API-Key': API_KEY },
      }),
    )
  })

  it('throws on error', async () => {
    mockFetch.mockResolvedValueOnce(serverError('Server error'))
    await expect(fetchDeviceLogs(DEVICE_ID, API_KEY)).rejects.toThrow('Server error')
  })
})

describe('fetchDeviceMetricsHistory', () => {
  it('returns time-ordered samples from nested data field with limit param', async () => {
    const samples = [
      { device_id: DEVICE_ID, cpu_percent: 20.0, memory_percent: 50.0, disk_percent: 30.0, network_latency_ms: 10.0, uptime_seconds: 1000, timestamp: '2026-08-03T10:00:00.000Z' },
      { device_id: DEVICE_ID, cpu_percent: 40.0, memory_percent: 51.0, disk_percent: 30.0, network_latency_ms: 11.0, uptime_seconds: 1030, timestamp: '2026-08-03T10:00:30.000Z' },
    ]
    mockFetch.mockResolvedValueOnce(ok({ data: samples }))
    const result = await fetchDeviceMetricsHistory(DEVICE_ID, API_KEY, 50)
    expect(result).toHaveLength(2)
    expect(result[1].cpu_percent).toBe(40.0)
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining(`/agent/${DEVICE_ID}/metrics/history?limit=50`),
      expect.objectContaining({
        headers: { 'X-Device-ID': DEVICE_ID, 'X-API-Key': API_KEY },
      }),
    )
  })

  it('throws on error', async () => {
    mockFetch.mockResolvedValueOnce(serverError('Server error'))
    await expect(fetchDeviceMetricsHistory(DEVICE_ID, API_KEY)).rejects.toThrow('Server error')
  })
})

describe('fetchDeviceAuditEvents', () => {
  it('returns audit events from nested data field with limit param', async () => {
    const events = [{ id: 2, event_type: 'permission_change', description: 'Root access granted', event_metadata: { permission: 'root_access' }, created_at: '2026-08-03T10:05:00.000Z' }]
    mockFetch.mockResolvedValueOnce(ok({ data: events }))
    const result = await fetchDeviceAuditEvents(DEVICE_ID, API_KEY, 50)
    expect(result).toHaveLength(1)
    expect(result[0].event_type).toBe('permission_change')
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining(`/agent/${DEVICE_ID}/audit?limit=50`),
      expect.objectContaining({
        headers: { 'X-Device-ID': DEVICE_ID, 'X-API-Key': API_KEY },
      }),
    )
  })

  it('throws on error', async () => {
    mockFetch.mockResolvedValueOnce(serverError('Server error'))
    await expect(fetchDeviceAuditEvents(DEVICE_ID, API_KEY)).rejects.toThrow('Server error')
  })
})

describe('fetchDeviceJobHistory', () => {
  it('returns job history from nested data field with limit param', async () => {
    const jobs = [
      {
        job_id: 'job-1',
        action: 'Log Rotation',
        description: null,
        status: 'completed',
        priority: 'low',
        payload: null,
        result: { ok: true },
        error_message: null,
        created_at: '2026-08-03T10:07:00.000Z',
        started_at: null,
        completed_at: '2026-08-03T10:07:05.000Z',
        updated_at: '2026-08-03T10:07:05.000Z',
      },
    ]
    mockFetch.mockResolvedValueOnce(ok({ data: jobs }))
    const result = await fetchDeviceJobHistory(DEVICE_ID, API_KEY, 50)
    expect(result).toHaveLength(1)
    expect(result[0].action).toBe('Log Rotation')
    expect(result[0].status).toBe('completed')
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining(`/agent/${DEVICE_ID}/jobs?limit=50`),
      expect.objectContaining({
        headers: { 'X-Device-ID': DEVICE_ID, 'X-API-Key': API_KEY },
      }),
    )
  })

  it('throws on error', async () => {
    mockFetch.mockResolvedValueOnce(serverError('Server error'))
    await expect(fetchDeviceJobHistory(DEVICE_ID, API_KEY)).rejects.toThrow('Server error')
  })
})
