/**
 * Polling intervals and client-side limits, in one place.
 *
 * Each value can be set with a VITE_* variable in frontend/.env.* (see
 * .env.example). The numbers here are the defaults and match the values that
 * used to be typed inline in each page.
 */

const env = import.meta.env || {};

function envNumber(name, fallback) {
  const value = Number(env[name]);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

// Polling intervals (milliseconds)
export const DASHBOARD_POLL_MS = envNumber('VITE_DASHBOARD_POLL_MS', 30000);
export const PULSE_POLL_MS = envNumber('VITE_PULSE_POLL_MS', 1000);
export const DEVICE_POLL_MS = envNumber('VITE_DEVICE_POLL_MS', 5000);
export const AI_CONVERSATION_POLL_MS = envNumber('VITE_AI_CONVERSATION_POLL_MS', 5000);
export const PENDING_APPROVALS_POLL_MS = envNumber('VITE_PENDING_APPROVALS_POLL_MS', 15000);

// Request timeouts (milliseconds)
export const ANALYTICS_TIMEOUT_MS = envNumber('VITE_ANALYTICS_TIMEOUT', 2000);

// Limits
// Must not exceed the backend's maximum page size for device history (200).
export const DEVICE_HISTORY_MAX_LIMIT = envNumber('VITE_DEVICE_HISTORY_MAX_LIMIT', 200);
export const MAX_AUTO_MONITORED_CARDS = envNumber('VITE_MAX_AUTO_MONITORED_CARDS', 20);
