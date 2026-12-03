/**
 * Frontend API origin configuration.
 *
 * Single source of truth for how the dashboard addresses the backend. The
 * axios client (services/api.js) and the non-axios callers (EventSource,
 * analytics, downloads) all derive their URLs from here so the origin and
 * /api/v1 prefix can never diverge.
 *
 * VITE_API_BASE_URL is empty in production (same-origin behind Apache), so the
 * helpers produce root-relative URLs then.
 */

export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';
export const API_VERSION = 'v1';
export const API_PREFIX = `${API_BASE_URL}/api/${API_VERSION}`;

/**
 * Build an absolute API URL from a leading-slash path (e.g. '/devices/...').
 * Centralizes the origin + /api/v1 prefix so EventSource and non-axios callers
 * never hardcode it and never diverge from the axios client's baseURL. When
 * VITE_API_BASE_URL is empty (same-origin) the result is root-relative.
 */
export const apiUrl = (path) => `${API_PREFIX}${path.startsWith('/') ? path : `/${path}`}`;

/**
 * The site origin the API base points at, with any trailing /api/vN removed.
 * Empty when the API is same-origin, so callers (e.g. the downloads page) can
 * use root-relative paths.
 */
export const apiSiteOrigin = () => API_BASE_URL.replace(/\/api\/v\d+\/?$/, '').replace(/\/$/, '');
