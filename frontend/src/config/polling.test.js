import { describe, expect, it } from 'vitest';
import * as polling from './polling';

const { envNumber } = polling;

describe('config/polling defaults', () => {
  // Regression guard: each default equals the literal it replaced.
  it.each([
    ['DASHBOARD_POLL_MS', 30000],
    ['PULSE_POLL_MS', 1000],
    ['DEVICE_POLL_MS', 5000],
    ['DEVICE_STATUS_POLL_MS', 10000],
    ['SITE_POLL_MS', 5000],
    ['AI_CONVERSATION_POLL_MS', 30000],
    ['PENDING_APPROVALS_POLL_MS', 15000],
    ['DATA_COLLECTION_POLL_MS', 2000],
    ['AI_PROPOSALS_POLL_MS', 60000],
    ['AI_PROPOSALS_NO_STREAM_POLL_MS', 2000],
    ['AI_PROPOSALS_STREAM_FALLBACK_MS', 120000],
    ['ALERT_SNOOZE_CHECK_MS', 5000],
    ['ALERT_ROTATE_MS', 4000],
    ['ANALYTICS_TIMEOUT_MS', 2000],
    ['DEVICE_HISTORY_MAX_LIMIT', 200],
    ['MAX_AUTO_MONITORED_CARDS', 20],
  ])('%s defaults to %d', (name, value) => {
    expect(polling[name]).toBe(value);
  });

  it('never lets the device history limit exceed the backend cap', () => {
    expect(polling.DEVICE_HISTORY_MAX_LIMIT).toBeLessThanOrEqual(polling.BACKEND_MAX_PAGE_SIZE);
  });
});

describe('envNumber', () => {
  it('uses a positive number from env', () => {
    expect(envNumber('X', 10, { X: '25' })).toBe(25);
  });

  it.each([[undefined], [''], ['  '], ['0'], ['-5'], ['abc'], ['Infinity']])(
    'falls back for %p',
    (raw) => {
      expect(envNumber('X', 10, { X: raw })).toBe(10);
    }
  );

  it('falls back when the variable is missing', () => {
    expect(envNumber('MISSING', 7, {})).toBe(7);
  });
});
