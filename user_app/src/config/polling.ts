/**
 * Polling intervals and client-side limits, in one place.
 *
 * Each value can be set with a VITE_* variable in user_app/.env.local (see
 * .env.example). The numbers here are the defaults and match the values that
 * used to be typed inline in each view.
 *
 * These are build-time constants: Vite bakes them into the bundle, so a
 * change needs a rebuild and a new app build, not a restart.
 *
 * Still inline (not moved yet): HomeDashboard's start-up back-off for status
 * (2 s, then 30 s), metrics (2 s, then 15 s) and history (5 s, then 30 s).
 * Start-up timing stays inline on purpose: the 100 ms credentials-ready check
 * in Permissions and the 500 ms SetupWizard steps.
 */

type EnvSource = Record<string, string | undefined>

const env: EnvSource = ((import.meta as { env?: EnvSource }).env ?? {}) as EnvSource

/** Read a positive number from VITE_* env; empty, 0, negative or junk falls back. */
export function envNumber(name: string, fallback: number, source: EnvSource = env): number {
  const raw = source[name]
  if (raw === undefined || raw === null || String(raw).trim() === '') return fallback
  const value = Number(raw)
  return Number.isFinite(value) && value > 0 ? value : fallback
}

// Polling intervals (milliseconds)
// Backend log/history sections refresh while the Logs page is open. Native
// application events live in a local file and refresh on a faster cadence so
// the page feels responsive without reloading the page.
export const LOGS_POLL_MS = envNumber('VITE_LOGS_POLL_MS', 5000)
export const APP_EVENTS_POLL_MS = envNumber('VITE_APP_EVENTS_POLL_MS', 2000)
// Home dashboard permission summary.
export const PERMISSIONS_POLL_MS = envNumber('VITE_PERMISSIONS_POLL_MS', 30000)
// The Permissions page refreshes faster because the user is looking at it and
// may be waiting for a decision to show up.
export const PERMISSIONS_PAGE_POLL_MS = envNumber('VITE_PERMISSIONS_PAGE_POLL_MS', 15000)
export const CONSENT_PROMPT_POLL_MS = envNumber('VITE_CONSENT_PROMPT_POLL_MS', 10000)

// Offline check after the agent is stopped (milliseconds)
export const OFFLINE_CHECK_TIMEOUT_MS = envNumber('VITE_OFFLINE_CHECK_TIMEOUT_MS', 12000)
export const OFFLINE_CHECK_INTERVAL_MS = envNumber('VITE_OFFLINE_CHECK_INTERVAL_MS', 1500)

// Limits
export const DEVICE_LOG_LIMIT = envNumber('VITE_DEVICE_LOG_LIMIT', 5)
