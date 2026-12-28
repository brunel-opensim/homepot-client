/**
 * HOMEPOT API Service
 *
 * Centralized API client for all backend communications.
 * Handles authentication, error handling, and request/response formatting.
 *
 * SECURITY: Authentication uses httpOnly cookies (set by the backend)
 * - Tokens are NOT stored in localStorage (XSS protection)
 * - Cookies are automatically sent with requests (withCredentials: true)
 * - Cookies are httpOnly (not accessible via JavaScript)
 */

import axios from 'axios';

import { API_PREFIX, apiUrl } from '@/config/api';
import { AI_QUERY_TIMEOUT_MS } from '@/utils/aiTimeouts';

// API Configuration
const API_TIMEOUT = import.meta.env.VITE_API_TIMEOUT || 30000;
// AI queries run synchronous CPU inference on the server: 40-120s is normal and
// a cold model load can take several minutes, so the default 30s is far too
// short. The value lives in utils/aiTimeouts.js alongside the message that
// explains the timeout, and is matched to Apache's ProxyTimeout (docs/ai-concurrency.md).

// Create axios instance with default config
const apiClient = axios.create({
  baseURL: API_PREFIX,
  withCredentials: true, // Required for httpOnly cookies
  timeout: API_TIMEOUT,
  headers: {
    'Content-Type': 'application/json',
  },
});

function handleResponseError(error) {
  if (error.response) {
    // Server responded with error status
    const { status, data } = error.response;

    switch (status) {
      case 401:
        // Unauthorized - handled by AuthContext interceptor
        // Don't redirect here to avoid conflicts
        break;
      case 403:
        console.error('Forbidden:', data.detail || 'Access denied');
        break;
      case 404:
        console.error('Not Found:', data.detail || 'Resource not found');
        break;
      case 500:
        console.error('Server Error:', data.detail || 'Internal server error');
        break;
      default:
        console.error('API Error:', data.detail || error.message);
    }
  } else if (error.request) {
    // Request made but no response received
    console.error('Network Error: No response from server');
  } else {
    // Error in request setup
    console.error('Request Error:', error.message);
  }

  return Promise.reject(error);
}

// Response interceptor - handle errors globally
apiClient.interceptors.response.use((response) => response, handleResponseError);

/**
 * API Service Object
 */
const api = {
  // Expose raw axios instance for interceptor access
  raw: apiClient,

  /**
   * Device taxonomy catalog (roles, OS families, capabilities).
   * Public and pre-authentication, cached by ETag on the backend.
   */
  getDeviceCatalog: async () => {
    const response = await apiClient.get('/device-catalog');
    return response.data;
  },

  // ==================== Authentication ====================

  auth: {
    /**
     * User signup
     */
    signup: async (userData) => {
      const response = await apiClient.post('/auth/signup', userData);
      return response.data;
    },

    /**
     * User login
     * Server sets httpOnly cookie (XSS protected)
     * Returns: { success: true, message: "Login successful", data: { username, is_admin } }
     */
    login: async (credentials) => {
      const response = await apiClient.post('/auth/login', credentials);
      return response.data;
    },

    /**
     * Logout - clears httpOnly cookie on server
     */
    logout: async () => {
      const response = await apiClient.post('/auth/logout');
      return response.data;
    },

    /**
     * Get current user info (from httpOnly cookie)
     */
    me: async () => {
      const response = await apiClient.get('/auth/me');
      return response.data;
    },
  },

  // ==================== Health & Status ====================

  health: {
    /**
     * Check API health
     */
    check: async () => {
      const response = await apiClient.get('/health');
      return response.data;
    },

    /**
     * Get System Pulse (Load Metrics)
     */
    getSystemPulse: async () => {
      const response = await apiClient.get('/health/system-pulse');
      return response.data;
    },

    /**
     * Get site health
     */
    getSiteHealth: async (siteId) => {
      const response = await apiClient.get(`/sites/${siteId}/health`);
      return response.data;
    },

    /**
     * Get device health
     */
    getDeviceHealth: async (deviceId) => {
      const response = await apiClient.get(`/health/devices/${deviceId}/health`);
      return response.data;
    },

    /**
     * Trigger health check
     */
    triggerHealthCheck: async (deviceId) => {
      const response = await apiClient.post(`/health/devices/${deviceId}/health`);
      return response.data;
    },
  },

  // ==================== Sites ====================

  sites: {
    /**
     * List all sites
     * @param {object} opts - { includeArchived: boolean }
     */
    list: async ({ includeArchived = false } = {}) => {
      const response = await apiClient.get('/sites/', {
        params: includeArchived ? { include_archived: true } : {},
      });
      return response.data;
    },

    /**
     * Get site details
     */
    get: async (siteId) => {
      const response = await apiClient.get(`/sites/${siteId}`);
      return response.data;
    },

    /**
     * Restore an archived site (flips is_active + lifecycle_state back to active)
     */
    restore: async (siteId) => {
      const response = await apiClient.post(`/sites/${siteId}/restore`);
      return response.data;
    },

    stats: async (siteId) => {
      const response = await apiClient.get(`/sites/${siteId}/stats`);
      return response.data;
    },

    /**
     * Site-scoped dashboard aggregate
     */
    getDashboard: async (siteId) => {
      const response = await apiClient.get(`/sites/${siteId}/dashboard`);
      return response.data;
    },

    /**
     * Create new site
     */
    create: async (siteData) => {
      const response = await apiClient.post('/sites/', siteData);
      return response.data;
    },

    /**
     * Update site
     */
    update: async (siteId, siteData) => {
      const response = await apiClient.put(`/sites/${siteId}`, siteData);
      return response.data;
    },

    /**
     * Delete site.
     * `mode` is 'archive' (default, reversible) or 'purge' (permanent).
     * Purge requires `confirm=true` on the backend, so it is always sent.
     */
    delete: async (siteId, mode = 'archive') => {
      const response = await apiClient.delete(`/sites/${siteId}`, {
        params: { mode, confirm: true },
      });
      return response.data;
    },

    /**
     * Toggle site monitoring
     */
    toggleMonitor: async (siteId, monitor) => {
      const response = await apiClient.put(`/sites/${siteId}/monitor?monitor=${monitor}`);
      return response.data;
    },

    /**
     * Generate (or regenerate) a bootstrap key for a site.
     * The plaintext key is returned and stored encrypted for re-display.
     */
    generateBootstrapKey: async (siteId) => {
      const response = await apiClient.post(`/sites/${siteId}/bootstrap-key`);
      return response.data;
    },

    /**
     * Retrieve the stored bootstrap key for a site so it can be reused.
     * Returns 404 when no key is configured.
     */
    getBootstrapKey: async (siteId) => {
      const response = await apiClient.get(`/sites/${siteId}/bootstrap-key`);
      return response.data;
    },

    /**
     * Revoke a site's bootstrap key, disabling bootstrap provisioning.
     */
    revokeBootstrapKey: async (siteId) => {
      const response = await apiClient.delete(`/sites/${siteId}/bootstrap-key`);
      return response.data;
    },

    /**
     * Email the site's current Site ID and bootstrap key plus a selected
     * installer download link to a device owner.
     */
    emailBootstrapKey: async (siteId, payload) => {
      const response = await apiClient.post(`/sites/${siteId}/bootstrap-key/email`, payload);
      return response.data;
    },
  },

  // ==================== Devices ====================

  devices: {
    /**
     * Create new device
     */
    create: async (siteId, deviceData) => {
      const response = await apiClient.post('/devices/device', deviceData);
      return response.data;
    },

    list: async () => {
      const response = await apiClient.get('/devices/device');
      return response.data;
    },

    getSiteId: async (siteId, { includeUnpaired = false } = {}) => {
      const response = await apiClient.get(`/devices/sites/${siteId}/devices`, {
        params: includeUnpaired ? { include_unpaired: true } : {},
      });
      return response.data;
    },

    /**
     * Suspend an active device (active -> suspended)
     */
    suspend: async (deviceId, { reason } = {}) => {
      const response = await apiClient.post(`/devices/device/${deviceId}/suspend`, { reason });
      return response.data;
    },

    /**
     * Resume/restore a suspended or unpaired device (back to active)
     */
    resume: async (deviceId) => {
      const response = await apiClient.post(`/devices/device/${deviceId}/resume`, {});
      return response.data;
    },

    getDeviceById: async (deviceId) => {
      const response = await apiClient.get(`/devices/device/${deviceId}`);
      return response.data;
    },

    getMetrics: async (deviceId, limit = 100) => {
      const response = await apiClient.get(`/devices/device/${deviceId}/metrics?limit=${limit}`);
      return response.data;
    },

    getAuditLogs: async (deviceId, limit = 50) => {
      const response = await apiClient.get(`/devices/device/${deviceId}/audit-logs?limit=${limit}`);
      return response.data;
    },

    getJobs: async (deviceId, limit = 50) => {
      const response = await apiClient.get(`/devices/device/${deviceId}/jobs?limit=${limit}`);
      return response.data;
    },

    getErrorLogs: async (deviceId, limit = 50) => {
      const response = await apiClient.get(`/devices/device/${deviceId}/error-logs?limit=${limit}`);
      return response.data;
    },

    getPostureEvents: async (deviceId, limit = 50) => {
      const response = await apiClient.get(
        `/devices/device/${deviceId}/posture-events?limit=${limit}`
      );
      return response.data;
    },

    getPushLogs: async (deviceId, limit = 50) => {
      const response = await apiClient.get(`/devices/device/${deviceId}/push-logs?limit=${limit}`);
      return response.data;
    },

    /**
     * Update device
     */
    update: async (deviceId, deviceData) => {
      const response = await apiClient.put(`/devices/device/${deviceId}`, deviceData);
      return response.data;
    },

    /**
     * Unpair a device on behalf of an operator (soft delete, reversible via
     * re-enrollment). Revokes credentials and hides the device from the
     * Dashboard while retaining its history.
     */
    retire: async (deviceId, { reason, idempotencyKey } = {}) => {
      const response = await apiClient.post(`/devices/device/${deviceId}/retire`, {
        reason,
        idempotency_key: idempotencyKey,
      });
      return response.data;
    },

    /**
     * Purge a device permanently (hard delete, irreversible).
     * Requires `confirm=true` on the backend, so it is always sent.
     * Unpair first if you want a reversible window.
     */
    delete: async (deviceId) => {
      const response = await apiClient.delete(`/devices/device/${deviceId}`, {
        params: { mode: 'purge', confirm: true },
      });
      return response.data;
    },

    /**
     * Get device configuration history
     */
    getHistory: async (deviceId) => {
      const response = await apiClient.get(`/metrics/configuration-history/${deviceId}`);
      return response.data.history;
    },

    /**
     * Delete configuration history item
     */
    deleteHistoryItem: async (historyId) => {
      const response = await apiClient.delete(`/metrics/configuration-history/${historyId}`);
      return response.data;
    },

    /**
     * Toggle device monitoring
     */
    toggleMonitor: async (deviceId, monitor) => {
      const response = await apiClient.put(
        `/devices/device/${deviceId}/monitor?monitor=${monitor}`
      );
      return response.data;
    },

    /**
     * Get device alerts
     */
    getAlerts: async (deviceId) => {
      const response = await apiClient.get(`/devices/device/${deviceId}/alerts`);
      return response.data;
    },

    /**
     * Get credential status for device
     */
    getCredentials: async (deviceId) => {
      const response = await apiClient.get(`/devices/device/${deviceId}/credentials`);
      return response.data;
    },

    /**
     * Get command history for device
     */
    getCommands: async (deviceId, limit = 50, offset = 0) => {
      const response = await apiClient.get(`/devices/device/${deviceId}/commands`, {
        params: { limit, offset },
      });
      return response.data;
    },

    /**
     * Get one command with its full execution result (stdout/stderr).
     * The history list only carries a compact summary.
     */
    getCommand: async (deviceId, commandId) => {
      const response = await apiClient.get(`/devices/device/${deviceId}/commands/${commandId}`);
      return response.data;
    },

    /**
     * Cancel a command that is still in flight (PENDING/SENT).
     * The technical exit strategy for a hung command or push.
     */
    cancelCommand: async (deviceId, commandId) => {
      const response = await apiClient.post(`/devices/${deviceId}/commands/${commandId}/cancel`);
      return response.data;
    },

    /**
     * Restart device
     */
    restart: async (deviceId) => {
      const response = await apiClient.post(`/devices/${deviceId}/restart`);
      return response.data;
    },

    /**
     * Trigger generic device action
     */
    triggerAction: async (deviceId, actionKey, actionData = {}, issuedBy = null) => {
      const payload = {
        command_type: actionKey,
        payload: actionData,
        issued_by: issuedBy,
      };
      const response = await apiClient.post(`/devices/${deviceId}/commands`, payload);
      return response.data;
    },

    /**
     * Preview the OS command a queued command would execute, without queueing.
     */
    previewAction: async (deviceId, actionKey, actionData = {}) => {
      const response = await apiClient.post(`/devices/${deviceId}/commands/preview`, {
        command_type: actionKey,
        payload: actionData,
      });
      return response.data;
    },

    requestPermission: async (deviceId, permission, action = 'grant') => {
      const response = await apiClient.post(`/devices/${deviceId}/commands`, {
        command_type: 'request_permission',
        payload: {
          data: {
            permission,
            action,
            requested_by: 'Dashboard technician',
          },
        },
      });
      return response.data;
    },
  },

  // ==================== Jobs ====================

  jobs: {
    /**
     * Create job
     */
    create: async (siteId, jobData) => {
      const response = await apiClient.post(`/jobs/sites/${siteId}/jobs`, jobData);
      return response.data;
    },

    /**
     * Get job status
     */
    getStatus: async (jobId) => {
      const response = await apiClient.get(`/jobs/${jobId}`);
      return response.data;
    },
  },

  // ==================== Agents ====================

  agents: {
    /**
     * List all agents
     */
    list: async () => {
      const response = await apiClient.get('/agents');
      return response.data;
    },

    /**
     * Get agent status
     */
    getStatus: async (deviceId) => {
      const response = await apiClient.get(`/agents/${deviceId}`);
      return response.data;
    },

    getListAgents: async () => {
      const response = await apiClient.get(`/agents`);
      return response.data;
    },
    /**
     * Send push notification to agent
     */
    sendPush: async (deviceId, notificationData) => {
      const response = await apiClient.post(`/agents/${deviceId}/push`, notificationData);
      return response.data;
    },

    /**
     * Start simulation
     */
    startSimulation: async () => {
      const response = await apiClient.post('/agents/simulation/start');
      return response.data;
    },

    /**
     * Stop simulation
     */
    stopSimulation: async () => {
      const response = await apiClient.post('/agents/simulation/stop');
      return response.data;
    },

    /**
     * Get simulation status
     */
    getSimulationStatus: async () => {
      const response = await apiClient.get('/agents/simulation/status');
      return response.data;
    },
  },

  // ==================== Push Notifications ====================

  push: {
    /**
     * Get VAPID public key for Web Push
     */
    getVapidKey: async () => {
      const response = await apiClient.get('/push/vapid-public-key');
      return response.data;
    },

    /**
     * Subscribe to push notifications
     */
    subscribe: async (subscriptionData) => {
      const response = await apiClient.post('/push/subscribe', subscriptionData);
      return response.data;
    },

    /**
     * Send notification to device
     */
    send: async (notificationData) => {
      const response = await apiClient.post('/push/send', notificationData);
      return response.data;
    },

    /**
     * Send bulk notifications
     */
    sendBulk: async (bulkData) => {
      const response = await apiClient.post('/push/send-bulk', bulkData);
      return response.data;
    },

    /**
     * Publish MQTT topic
     */
    publishMqtt: async (topicData) => {
      const response = await apiClient.post('/push/mqtt/publish', topicData);
      return response.data;
    },

    /**
     * List all platforms
     */
    listPlatforms: async () => {
      const response = await apiClient.get('/push/platforms');
      return response.data;
    },

    /**
     * Get platform info
     */
    getPlatformInfo: async (platform) => {
      const response = await apiClient.get(`/push/platforms/${platform}/info`);
      return response.data;
    },

    /**
     * Send test notification
     */
    sendTest: async (platform, deviceToken) => {
      const response = await apiClient.post('/push/test', null, {
        params: { platform, device_token: deviceToken },
      });
      return response.data;
    },
  },

  // ==================== Analytics ====================

  analytics: {
    /**
     * Get dashboard metrics (CPU, Alerts)
     */
    getDashboardMetrics: async () => {
      const response = await apiClient.get('/analytics/dashboard-metrics');
      return response.data;
    },
  },

  // ==================== Client Management ====================

  client: {
    /**
     * Get client status
     */
    getStatus: async () => {
      const response = await apiClient.get('/client/status');
      return response.data;
    },

    /**
     * Connect client
     */
    connect: async () => {
      const response = await apiClient.post('/client/connect');
      return response.data;
    },

    /**
     * Disconnect client
     */
    disconnect: async () => {
      const response = await apiClient.post('/client/disconnect');
      return response.data;
    },

    /**
     * Get version
     */
    getVersion: async () => {
      const response = await apiClient.get('/client/version');
      return response.data;
    },
  },

  // ==================== Tenants ====================

  tenants: {
    list: async () => {
      const response = await apiClient.get('/tenants/');
      return response.data;
    },

    get: async (tenantId) => {
      const response = await apiClient.get(`/tenants/${tenantId}`);
      return response.data;
    },

    create: async (tenantData) => {
      const response = await apiClient.post('/tenants/', tenantData);
      return response.data;
    },

    update: async (tenantId, tenantData) => {
      const response = await apiClient.put(`/tenants/${tenantId}`, tenantData);
      return response.data;
    },

    delete: async (tenantId) => {
      const response = await apiClient.delete(`/tenants/${tenantId}`);
      return response.data;
    },

    // Tenant member management
    listMembers: async (tenantId) => {
      const response = await apiClient.get(`/tenants/${tenantId}/members`);
      return response.data;
    },

    addMember: async (tenantId, memberData) => {
      const response = await apiClient.post(`/tenants/${tenantId}/members`, memberData);
      return response.data;
    },

    updateMemberRole: async (tenantId, membershipId, roleData) => {
      const response = await apiClient.put(
        `/tenants/${tenantId}/members/${membershipId}`,
        roleData
      );
      return response.data;
    },

    removeMember: async (tenantId, membershipId) => {
      const response = await apiClient.delete(`/tenants/${tenantId}/members/${membershipId}`);
      return response.data;
    },

    // Site member management (scoped under a tenant)
    listSiteMembers: async (tenantId, siteId) => {
      const response = await apiClient.get(`/tenants/${tenantId}/sites/${siteId}/members`);
      return response.data;
    },

    addSiteMember: async (tenantId, siteId, memberData) => {
      const response = await apiClient.post(
        `/tenants/${tenantId}/sites/${siteId}/members`,
        memberData
      );
      return response.data;
    },

    updateSiteMemberRole: async (tenantId, siteId, membershipId, roleData) => {
      const response = await apiClient.put(
        `/tenants/${tenantId}/sites/${siteId}/members/${membershipId}`,
        roleData
      );
      return response.data;
    },

    removeSiteMember: async (tenantId, siteId, membershipId) => {
      const response = await apiClient.delete(
        `/tenants/${tenantId}/sites/${siteId}/members/${membershipId}`
      );
      return response.data;
    },

    // My memberships
    getMyMemberships: async () => {
      const response = await apiClient.get('/tenants/me/memberships');
      return response.data;
    },
  },

  // ==================== Enrolment Intents ====================
  enrolmentIntents: {
    create: async (siteId, payload) => {
      const response = await apiClient.post(`/sites/${siteId}/enrolment-intents`, payload);
      return response.data;
    },

    list: async (siteId, status = null, limit = 50, offset = 0) => {
      const params = { limit, offset };
      if (status) params.status = status;
      const response = await apiClient.get(`/sites/${siteId}/enrolment-intents`, { params });
      return response.data;
    },

    get: async (siteId, intentId) => {
      const response = await apiClient.get(`/sites/${siteId}/enrolment-intents/${intentId}`);
      return response.data;
    },

    updateStatus: async (siteId, intentId, payload) => {
      const response = await apiClient.put(
        `/sites/${siteId}/enrolment-intents/${intentId}`,
        payload
      );
      return response.data;
    },

    regenerateToken: async (siteId, intentId) => {
      const response = await apiClient.post(
        `/sites/${siteId}/enrolment-intents/${intentId}/regenerate-token`
      );
      return response.data;
    },
  },

  // ==================== Dashboard ====================

  dashboard: {
    /**
     * Global dashboard aggregate summary
     * Returns counts by lifecycle, connectivity, and health state
     */
    summary: async () => {
      const response = await apiClient.get('/dashboard/summary');
      return response.data;
    },
  },

  ai: {
    /**
     * Query the AI with a natural language question
     * @param {string} query - The user's question
     * @param {string} [deviceId] - Optional device context
     * @param {string} [role] - Optional user role context
     * @param {string} [mode] - Optional intent override: 'auto' | 'knowledge'
     *   | 'diagnostic'. Omitted (or 'auto') lets the backend heuristics decide.
     * @param {AbortSignal} [signal] - Optional abort signal. Aborting only stops
     *   this page waiting; pair it with `api.ai.cancel(queryId)` so the server
     *   discards the answer instead of remembering it (docs/ai-concurrency.md).
     * @param {string} [queryId] - Client-generated id for this query, sent back
     *   to `api.ai.cancel` if the technician presses Stop/Esc.
     * @param {boolean} [agentic] - Enable the tool-calling agent loop so action
     *   requests become tracked proposals (required for AI Proposals).
     */
    query: async (
      query,
      deviceId = null,
      role = null,
      mode = null,
      signal,
      queryId = null,
      history = null,
      sessionId = null,
      runId = null,
      agentic = false
    ) => {
      const payload = { query };
      if (deviceId) {
        payload.device_id = deviceId;
      }
      if (role) {
        payload.role = role;
      }
      if (mode) {
        payload.mode = mode;
      }
      if (queryId) {
        payload.query_id = queryId;
      }
      if (history && history.length) {
        payload.history = history;
      }
      if (sessionId) {
        payload.session_id = sessionId;
      }
      if (runId) {
        payload.run_id = runId;
      }
      if (agentic) {
        payload.agentic = true;
      }
      // AI inference (local LLM, CPU) can take well over a minute, and cold
      // model loads longer still -- use the AI-specific timeout.
      const response = await apiClient.post('/ai/query', payload, {
        timeout: AI_QUERY_TIMEOUT_MS,
        signal,
      });
      return response.data;
    },

    /**
     * Abandon an in-flight AI query (Stop/Esc).
     *
     * A transport-level abort is not enough: the API runs behind Apache and a
     * BaseHTTPMiddleware that both swallow the disconnect, so the server is told
     * explicitly. Fire-and-forget: `{ cancelled: false }` just means the query
     * had already finished (nothing was left to cancel).
     *
     * @param {string} queryId - The id sent with the query.
     */
    cancel: async (queryId) => {
      const response = await apiClient.post('/ai/query/cancel', { query_id: queryId });
      return response.data;
    },

    /**
     * Get system anomalies
     */
    getAnomalies: async () => {
      const response = await apiClient.get('/ai/anomalies');
      return response.data;
    },

    /**
     * Get the currently active LLM provider
     */
    getProvider: async () => {
      const response = await apiClient.get('/ai/provider');
      return response.data;
    },

    /**
     * Switch the active LLM provider (admin only)
     */
    setProvider: async (provider) => {
      const response = await apiClient.put(`/ai/provider?provider=${encodeURIComponent(provider)}`);
      return response.data;
    },

    setProviderKey: async (provider, apiKey) => {
      const response = await apiClient.put(
        `/ai/provider/key?provider=${encodeURIComponent(provider)}&api_key=${encodeURIComponent(apiKey)}`
      );
      return response.data;
    },

    /**
     * Cross-session task aggregation for AI action plans (Phase E).
     * Returns plan counts by status over a rolling window plus recent plans.
     * @param {number} [days=30] - Aggregation window in days.
     * @param {string} [createdBy] - Optional creator filter (e.g. user id).
     * @param {string} [osFamily] - Optional OS family filter.
     * @param {string} [recentStatus] - Optional status filter for the recent list.
     */
    getPlanSummary: async (days = 30, createdBy = null, osFamily = null, recentStatus = null) => {
      const params = { days };
      if (createdBy) {
        params.created_by = createdBy;
      }
      if (osFamily) {
        params.os_family = osFamily;
      }
      if (recentStatus) {
        params.recent_status = recentStatus;
      }
      const response = await apiClient.get('/ai/action-plans/summary', { params });
      return response.data;
    },

    /**
     * Per-action-type AI delegation reliability metrics (Phase D/E).
     * @param {number} [days=30] - Metrics window in days.
     * @param {string} [actionType] - Optional action-type filter.
     */
    getReliability: async (days = 30, actionType = null, osFamily = null) => {
      const params = { days };
      if (actionType) {
        params.action_type = actionType;
      }
      if (osFamily) {
        params.os_family = osFamily;
      }
      const response = await apiClient.get('/ai/reliability', { params });
      return response.data;
    },

    /**
     * Current autonomy levels per action type (Phase D).
     */
    getAutonomy: async (osFamily = null) => {
      const params = {};
      if (osFamily) params.os_family = osFamily;
      const response = await apiClient.get('/ai/autonomy', { params });
      return response.data;
    },

    getCalibration: async (days = 30, osFamily = null) => {
      const params = { days };
      if (osFamily) params.os_family = osFamily;
      const response = await apiClient.get('/ai/calibration', { params });
      return response.data;
    },

    getComposeTemplates: async () => {
      const response = await apiClient.get('/ai/compose-templates');
      return response.data;
    },
  },

  // Investigation sessions (backend-owned AI investigations).
  investigations: {
    create: async (title = null, siteId = null, deviceId = null) => {
      const response = await apiClient.post('/investigations', {
        title,
        site_id: siteId,
        device_id: deviceId,
      });
      return response.data;
    },
    list: async (includeArchived = false, limit = 50, offset = 0) => {
      const response = await apiClient.get('/investigations', {
        params: { include_archived: includeArchived, limit, offset },
      });
      return response.data;
    },
    get: async (sessionId) => {
      const response = await apiClient.get(`/investigations/${encodeURIComponent(sessionId)}`);
      return response.data;
    },
    resume: async (sessionId) => {
      const response = await apiClient.post(
        `/investigations/${encodeURIComponent(sessionId)}/resume`
      );
      return response.data;
    },
    update: async (sessionId, { title, status } = {}) => {
      const response = await apiClient.patch(`/investigations/${encodeURIComponent(sessionId)}`, {
        title,
        status,
      });
      return response.data;
    },
    addMessage: async (sessionId, { role, content, trust, routing, sources } = {}) => {
      const response = await apiClient.post(
        `/investigations/${encodeURIComponent(sessionId)}/messages`,
        { role, content, trust, routing, sources }
      );
      return response.data;
    },
    listMessages: async (sessionId) => {
      const response = await apiClient.get(
        `/investigations/${encodeURIComponent(sessionId)}/messages`
      );
      return response.data;
    },
    createRun: async (sessionId, messageId = null, status = 'pending') => {
      const response = await apiClient.post(
        `/investigations/${encodeURIComponent(sessionId)}/runs`,
        { message_id: messageId, status }
      );
      return response.data;
    },
    updateRun: async (sessionId, runId, { status, error } = {}) => {
      const response = await apiClient.patch(
        `/investigations/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}`,
        { status, error }
      );
      return response.data;
    },
    eventsUrl: (sessionId, runId) =>
      apiUrl(
        `/investigations/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}/events`
      ),
  },

  // AI action-delegation proposals (Phase 2). Technicians review and
  // approve/reject plans the AI proposed; nothing is executed here.
  aiProposals: {
    /**
     * List action plans, newest first, scoped to the caller's devices.
     * @param {string} [status] - Optional plan status filter
     */
    list: async (status = null, limit = 50, offset = 0) => {
      const params = { limit, offset };
      if (status) {
        params.status = status;
      }
      const response = await apiClient.get('/ai/action-plans', { params });
      return response.data;
    },

    /**
     * Get a single action plan by id.
     */
    get: async (planId) => {
      const response = await apiClient.get(`/ai/action-plans/${planId}`);
      return response.data;
    },

    /**
     * Approve an action plan (records the decision; does not execute).
     */
    approve: async (planId, reason = null) => {
      const response = await apiClient.post(`/ai/action-plans/${planId}/approve`, {
        reason,
      });
      return response.data;
    },

    /**
     * Approve one step that carries its own human gate (Phase A item 4).
     * Plan-level approval is still required; this releases a single
     * `approval_required` step and dispatches it when it is ready.
     */
    approveStep: async (planId, stepId, reason = null) => {
      const response = await apiClient.post(`/ai/action-plans/${planId}/steps/${stepId}/approve`, {
        reason,
      });
      return response.data;
    },

    /**
     * Reject an action plan.
     */
    reject: async (planId, reason = null) => {
      const response = await apiClient.post(`/ai/action-plans/${planId}/reject`, {
        reason,
      });
      return response.data;
    },

    /**
     * Execute an approved action plan (Phase 3).
     * Queues the underlying device commands asynchronously; the plan moves to
     * `executing` and its outcome is filled in once devices report back.
     */
    execute: async (planId) => {
      const response = await apiClient.post(`/ai/action-plans/${planId}/execute`);
      return response.data;
    },

    /**
     * Execute an approved plan and wait for a terminal outcome.
     */
    executeAndWait: async (planId, timeoutSeconds = 60) => {
      const response = await apiClient.post(`/ai/action-plans/${planId}/execute-and-wait`, null, {
        params: { timeout_seconds: timeoutSeconds },
      });
      return response.data;
    },

    /**
     * Dry-run an action plan (non-destructive preview). No commands are queued.
     */
    dryRun: async (planId) => {
      const response = await apiClient.post(`/ai/action-plans/${planId}/dry-run`);
      return response.data;
    },
  },
};

/**
 * Helper functions for common operations
 */
export const apiHelpers = {
  /**
   * Format error message from API response
   */
  formatError: (error) => {
    if (error.response?.data?.detail) {
      return error.response.data.detail;
    }
    if (error.message) {
      return error.message;
    }
    return 'An unknown error occurred';
  },

  /**
   * Convert base64 URL-safe string to Uint8Array (for VAPID key)
   */
  urlBase64ToUint8Array: (base64String) => {
    const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
    const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');

    const rawData = window.atob(base64);
    const outputArray = new Uint8Array(rawData.length);

    for (let i = 0; i < rawData.length; ++i) {
      outputArray[i] = rawData.charCodeAt(i);
    }
    return outputArray;
  },
};

export default api;
