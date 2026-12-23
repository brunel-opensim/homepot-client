package com.homepot.agent;

import org.json.JSONException;
import org.json.JSONObject;

/** Parse the deterministic status JSON shared between app processes. */
final class AgentStatusJson {

    private AgentStatusJson() {}

    static AgentStatus fromJson(String raw) throws JSONException {
        JSONObject json = new JSONObject(raw == null ? "{}" : raw);
        String state = json.optString("state", AgentStatus.STATE_STOPPED);
        String lastHeartbeat = optionalString(json, "lastHeartbeat");
        String lastBackendError = optionalString(json, "lastBackendError");
        String lastRuntimeError = optionalString(json, "lastRuntimeError");
        String localHealth = optionalString(json, "localHealth");
        if (localHealth == null || localHealth.trim().isEmpty()) {
            localHealth = AgentStatus.localHealth(state, lastRuntimeError);
        }
        String backendReachability = optionalString(
            json,
            "backendReachability"
        );
        if (
            backendReachability == null ||
            backendReachability.trim().isEmpty()
        ) {
            backendReachability = AgentStatus.backendReachability(
                state,
                lastBackendError,
                lastHeartbeat
            );
        }
        return new AgentStatus(
            state,
            json.optBoolean("running", false),
            json.optString("runtimeVersion", ""),
            json.optString("osDetails", ""),
            lastHeartbeat,
            lastBackendError,
            json.optInt("restartCount", 0),
            json.optBoolean("pushTokenPresent", false),
            json.optBoolean("pushAvailable", false),
            json.optString("pushChannel", "unavailable"),
            json.optBoolean("pollingFallback", true),
            json.optBoolean("batteryOptimizationIgnored", false),
            json.optBoolean("provisioned", false),
            optionalString(json, "deviceId"),
            optionalString(json, "siteId"),
            json.optBoolean("unpaired", false),
            json.optBoolean("notificationPermission", false),
            json.optBoolean("rollbackSupported", false),
            localHealth,
            backendReachability,
            lastRuntimeError
        );
    }

    private static String optionalString(JSONObject json, String key) {
        if (!json.has(key) || json.isNull(key)) {
            return null;
        }
        return json.optString(key, null);
    }
}
