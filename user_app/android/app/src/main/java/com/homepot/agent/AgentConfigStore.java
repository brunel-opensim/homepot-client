package com.homepot.agent;

import android.content.Context;
import android.content.SharedPreferences;
import java.util.Iterator;
import java.util.Map;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * App-private native store shared with Capacitor Preferences.
 *
 * <p>Capacitor Preferences on Android uses the SharedPreferences group named
 * {@code CapacitorStorage}. The web onboarding flow writes {@code homepot_*}
 * keys there, and the Python credential adapter reads/writes the same keys
 * through this store, so there is a single credential copy. The stable
 * {@code agent_identity} key stays unprefixed so a UI credentials clear cannot
 * remove it.
 */
public class AgentConfigStore {

    static final String PREFS_NAME = "CapacitorStorage";
    static final String KEY_PREFIX = "homepot_";
    static final String IDENTITY_KEY = "agent_identity";
    private static final String CONFIG_KEY = "homepot_agent_config";

    private final SharedPreferences preferences;
    private final Object lock = new Object();

    public AgentConfigStore(Context context) {
        this(
            context
                .getApplicationContext()
                .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        );
    }

    AgentConfigStore(SharedPreferences preferences) {
        this.preferences = preferences;
    }

    /** Return all persisted values as a JSON object string for Chaquopy. */
    public String readAllJson() {
        synchronized (lock) {
            JSONObject result = new JSONObject();
            Map<String, ?> all = preferences.getAll();
            for (Map.Entry<String, ?> entry : all.entrySet()) {
                Object value = entry.getValue();
                if (value == null) {
                    continue;
                }
                try {
                    result.put(entry.getKey(), String.valueOf(value));
                } catch (JSONException error) {
                    // JSON keys are strings; this should not occur.
                }
            }
            return result.toString();
        }
    }

    /** Replace the persisted map from a JSON object string. */
    public void writeAllJson(String json) {
        synchronized (lock) {
            JSONObject values;
            try {
                values = new JSONObject(
                    json == null || json.trim().isEmpty() ? "{}" : json
                );
            } catch (JSONException error) {
                throw new IllegalArgumentException(
                    "Native config store payload is not valid JSON",
                    error
                );
            }
            SharedPreferences.Editor editor = preferences.edit();
            editor.clear();
            Iterator<String> keys = values.keys();
            while (keys.hasNext()) {
                String key = keys.next();
                if (values.isNull(key)) {
                    continue;
                }
                editor.putString(key, String.valueOf(values.opt(key)));
            }
            editor.commit();
        }
    }

    /** Remove every persisted key. */
    public void clear() {
        synchronized (lock) {
            preferences.edit().clear().commit();
        }
    }

    /**
     * Remove stored credentials and local configuration while preserving the
     * stable {@code agent_identity} used before provisioning.
     */
    public void clearCredentials() {
        synchronized (lock) {
            SharedPreferences.Editor editor = preferences.edit();
            for (String key : preferences.getAll().keySet()) {
                if (!IDENTITY_KEY.equals(normalizeKey(key))) {
                    editor.remove(key);
                }
            }
            editor.commit();
        }
    }

    private static String normalizeKey(String key) {
        String logical = key;
        if (logical.startsWith(KEY_PREFIX)) {
            logical = logical.substring(KEY_PREFIX.length());
        }
        if ("device_os".equals(logical)) {
            return "os_details";
        }
        return logical;
    }

    private String getLogical(String logical, String... aliases) {
        String[] candidates = new String[2 + aliases.length * 2];
        candidates[0] = logical;
        candidates[1] = KEY_PREFIX + logical;
        int index = 2;
        for (String alias : aliases) {
            candidates[index++] = alias;
            candidates[index++] = KEY_PREFIX + alias;
        }
        synchronized (lock) {
            for (String candidate : candidates) {
                if (preferences.contains(candidate)) {
                    String value = preferences.getString(candidate, null);
                    if (value != null) {
                        return value;
                    }
                }
            }
        }
        return null;
    }

    private boolean hasValue(String value) {
        return value != null && !value.trim().isEmpty();
    }

    /** Return true when the device has the credentials needed to run. */
    public boolean isProvisioned() {
        return (
            hasValue(getDeviceId()) &&
            hasValue(getApiKey()) &&
            hasValue(getBackendUrl())
        );
    }

    public String getDeviceId() {
        return getLogical("device_id");
    }

    public String getApiKey() {
        return getLogical("api_key");
    }

    public String getSiteId() {
        return getLogical("site_id");
    }

    public String getBackendUrl() {
        return getLogical("backend_url");
    }

    public String getDeviceName() {
        return getLogical("device_name");
    }

    public String getDeviceType() {
        return getLogical("device_type");
    }

    public String getDeviceOs() {
        return getLogical("os_details", "device_os");
    }

    public boolean hasPushToken() {
        return hasValue(getPushToken());
    }

    public String getPushToken() {
        return getLogical("device_token", "push_token", "fcm_token");
    }

    /** Persist the FCM token in the shared native namespace without logging it. */
    public void savePushToken(String token) {
        if (token == null || token.trim().isEmpty()) {
            return;
        }
        String value = token.trim();
        synchronized (lock) {
            String targetKey = null;
            for (String candidate : new String[] {
                "device_token",
                KEY_PREFIX + "device_token",
                "push_token",
                KEY_PREFIX + "push_token",
                "fcm_token",
                KEY_PREFIX + "fcm_token",
            }) {
                if (preferences.contains(candidate)) {
                    targetKey = candidate;
                    break;
                }
            }
            if (targetKey == null) {
                targetKey = KEY_PREFIX + "device_token";
            }
            preferences.edit().putString(targetKey, value).commit();
        }
    }

    /** Return the optional native config overlay JSON, or an empty object. */
    public String getConfigJson() {
        synchronized (lock) {
            String raw = preferences.getString(CONFIG_KEY, null);
            if (raw == null || raw.trim().isEmpty()) {
                return "{}";
            }
            return raw;
        }
    }
}
