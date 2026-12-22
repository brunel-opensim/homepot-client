import { describe, expect, it } from 'vitest'
import * as polling from '../config/polling'

const { envNumber } = polling

describe('config/polling defaults', () => {
  // Regression guard: each default equals the literal it replaced.
  it.each([
    ['LOGS_POLL_MS', 5000],
    ['APP_EVENTS_POLL_MS', 2000],
    ['PERMISSIONS_POLL_MS', 30000],
    ['PERMISSIONS_PAGE_POLL_MS', 15000],
    ['CONSENT_PROMPT_POLL_MS', 10000],
    ['OFFLINE_CHECK_TIMEOUT_MS', 12000],
    ['OFFLINE_CHECK_INTERVAL_MS', 1500],
    ['DEVICE_LOG_LIMIT', 5],
  ] as const)('%s defaults to %d', (name, value) => {
    expect(polling[name]).toBe(value)
  })
})

describe('envNumber', () => {
  it('uses a positive number from env', () => {
    expect(envNumber('X', 10, { X: '25' })).toBe(25)
  })

  it.each([[undefined], [''], ['  '], ['0'], ['-5'], ['abc'], ['Infinity']])(
    'falls back for %p',
    (raw) => {
      expect(envNumber('X', 10, { X: raw })).toBe(10)
    }
  )

  it('falls back when the variable is missing', () => {
    expect(envNumber('MISSING', 7, {})).toBe(7)
  })
})
