/**
 * Polling intervals and client-side limits, in one place.
 *
 * Each value can be set with a VITE_* variable in frontend/.env.* (see
 * .env.example). The numbers here are the defaults and match the values that
 * used to be typed inline in each page.
 *
 * These are build-time constants: Vite bakes them into the bundle, so a
 * change needs a rebuild and redeploy, not a service restart.
 *
 * Still inline (not moved yet):
 * - PushReview: the 2 s lifecycle check after a push (30 attempts).
 * - DeviceDetail: the 5 min wait for a command result on the live stream.
 * UI feedback delays stay inline on purpose: "copied" badges, the 500 ms
 * re-fetch after toggling simulation, redirects and debounce timers.
 */

const env = import.meta.env || {};

/** Read a positive number from VITE_* env; empty, 0, negative or junk falls back. */
export function envNumber(name, fallback, source = env) {
  const raw = source[name];
  if (raw === undefined || raw === null || String(raw).trim() === '') return fallback;
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

// Polling intervals (milliseconds)
export const DASHBOARD_POLL_MS = envNumber('VITE_DASHBOARD_POLL_MS', 30000);
export const PULSE_POLL_MS = envNumber('VITE_PULSE_POLL_MS', 1000);
// Device live view: DeviceDetail, DeviceHistory, PushReview.
export const DEVICE_POLL_MS = envNumber('VITE_DEVICE_POLL_MS', 5000);
// DeviceDetail connectivity refresh (emulator heartbeats every 10 s).
export const DEVICE_STATUS_POLL_MS = envNumber('VITE_DEVICE_STATUS_POLL_MS', 10000);
export const SITE_POLL_MS = envNumber('VITE_SITE_POLL_MS', 5000);
export const AI_CONVERSATION_POLL_MS = envNumber('VITE_AI_CONVERSATION_POLL_MS', 30000);
export const PENDING_APPROVALS_POLL_MS = envNumber('VITE_PENDING_APPROVALS_POLL_MS', 15000);
export const DATA_COLLECTION_POLL_MS = envNumber('VITE_DATA_COLLECTION_POLL_MS', 2000);
// AI proposals: periodic refresh, polling when EventSource is unavailable,
// and the safety refresh while the live stream is open.
export const AI_PROPOSALS_POLL_MS = envNumber('VITE_AI_PROPOSALS_POLL_MS', 60000);
export const AI_PROPOSALS_NO_STREAM_POLL_MS = envNumber(
  'VITE_AI_PROPOSALS_NO_STREAM_POLL_MS',
  2000
);
export const AI_PROPOSALS_STREAM_FALLBACK_MS = envNumber(
  'VITE_AI_PROPOSALS_STREAM_FALLBACK_MS',
  120000
);
// Active alerts ticker on the dashboard.
export const ALERT_SNOOZE_CHECK_MS = envNumber('VITE_ALERT_SNOOZE_CHECK_MS', 5000);
export const ALERT_ROTATE_MS = envNumber('VITE_ALERT_ROTATE_MS', 4000);

// Request timeouts (milliseconds)
export const ANALYTICS_TIMEOUT_MS = envNumber('VITE_ANALYTICS_TIMEOUT_MS', 2000);

// Limits
// The backend caps device history at API__MAX_PAGE_SIZE (200 by default), so
// a larger value would silently return fewer rows and hide "load more".
export const BACKEND_MAX_PAGE_SIZE = 200;
export const DEVICE_HISTORY_MAX_LIMIT = Math.min(
  envNumber('VITE_DEVICE_HISTORY_MAX_LIMIT', 200),
  BACKEND_MAX_PAGE_SIZE
);
export const MAX_AUTO_MONITORED_CARDS = envNumber('VITE_MAX_AUTO_MONITORED_CARDS', 20);
