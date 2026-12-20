package com.homepot.agent;

import org.json.JSONException;
import org.json.JSONObject;

/** Parse the deterministic status JSON shared between app processes. */
final class AgentStatusJson {

    private AgentStatusJson() {}

    static AgentStatus fromJson(String raw) throws JSONException {
        JSONObject json = new JSONObject(raw == null ? "{}" : raw);
        return new AgentStatus(
            json.optString("state", AgentStatus.STATE_STOPPED),
            json.optBoolean("running", false),
            json.optString("runtimeVersion", ""),
            json.optString("osDetails", ""),
            optionalString(json, "lastHeartbeat"),
            optionalString(json, "lastBackendError"),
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
            json.optBoolean("rollbackSupported", false)
        );
    }

    private static String optionalString(JSONObject json, String key) {
        if (!json.has(key) || json.isNull(key)) {
            return null;
        }
        return json.optString(key, null);
    }
}
