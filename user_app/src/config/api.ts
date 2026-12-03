const DEFAULT_API_BASE_URL = 'http://localhost:8000/api/v1'
const configuredApiBaseUrl = import.meta.env.VITE_API_BASE_URL

export const apiBaseUrl = (
  configuredApiBaseUrl || DEFAULT_API_BASE_URL
).replace(/\/$/, '')

// The backend origin without any /api/v1 suffix. The agent and emulator attach
// their own /api/v1, so callers that persist a backend_url (setup wizard,
// claim flow) need the bare origin. Derived from the same configured base as
// apiBaseUrl so the two can never disagree.
export const backendBaseUrl = apiBaseUrl.replace(/\/api\/v\d+\/?$/, '')
