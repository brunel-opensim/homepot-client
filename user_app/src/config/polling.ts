/**
 * Polling intervals and client-side limits, in one place.
 *
 * Each value can be set with a VITE_* variable in user_app/.env (see
 * .env.example). The numbers here are the defaults and match the values that
 * used to be typed inline in each view.
 */

function envNumber(name: string, fallback: number): number {
  const raw = (import.meta.env as Record<string, string | undefined>)[name]
  const value = Number(raw)
  return Number.isFinite(value) && value > 0 ? value : fallback
}

// Polling intervals (milliseconds)
export const LOGS_POLL_MS = envNumber('VITE_LOGS_POLL_MS', 15000)
export const PERMISSIONS_POLL_MS = envNumber('VITE_PERMISSIONS_POLL_MS', 30000)
export const CONSENT_PROMPT_POLL_MS = envNumber('VITE_CONSENT_PROMPT_POLL_MS', 10000)

// Offline check after the agent is stopped (milliseconds)
export const OFFLINE_CHECK_TIMEOUT_MS = envNumber('VITE_OFFLINE_CHECK_TIMEOUT_MS', 12000)
export const OFFLINE_CHECK_INTERVAL_MS = envNumber('VITE_OFFLINE_CHECK_INTERVAL_MS', 1500)

// Limits
export const DEVICE_LOG_LIMIT = envNumber('VITE_DEVICE_LOG_LIMIT', 5)
