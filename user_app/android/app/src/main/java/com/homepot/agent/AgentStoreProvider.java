package com.homepot.agent;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Main-process credential store provider used by the {@code :agent} process.
 *
 * <p>Only the main app process touches {@code SharedPreferences} and the
 * Android Keystore-backed key directly. The {@code :agent} process uses
 * {@link AgentConfigStore}'s remote facade to call this non-exported provider,
 * keeping one consistent encrypted store across processes and preserving the
 * existing WebView/test preference behavior.
 */
public class AgentStoreProvider extends ContentProvider {

    static final String AUTHORITY_SUFFIX = ".agentstore";
    static final String KEY_VALUE = "value";
    static final String KEY_ERROR = "error";

    static final String METHOD_READ_ALL_JSON = "readAllJson";
    static final String METHOD_WRITE_ALL_JSON = "writeAllJson";
    static final String METHOD_GET_VALUE = "getValue";
    static final String METHOD_SET_VALUES = "setValues";
    static final String METHOD_REMOVE_KEYS = "removeKeys";
    static final String METHOD_GET_KEYS = "getKeys";
    static final String METHOD_CLEAR = "clear";
    static final String METHOD_CLEAR_CREDENTIALS = "clearCredentials";
    static final String METHOD_IS_PROVISIONED = "isProvisioned";
    static final String METHOD_GET_DEVICE_ID = "getDeviceId";
    static final String METHOD_GET_API_KEY = "getApiKey";
    static final String METHOD_GET_SITE_ID = "getSiteId";
    static final String METHOD_GET_BACKEND_URL = "getBackendUrl";
    static final String METHOD_GET_DEVICE_NAME = "getDeviceName";
    static final String METHOD_GET_DEVICE_TYPE = "getDeviceType";
    static final String METHOD_GET_DEVICE_OS = "getDeviceOs";
    static final String METHOD_HAS_PUSH_TOKEN = "hasPushToken";
    static final String METHOD_GET_PUSH_TOKEN = "getPushToken";
    static final String METHOD_SAVE_PUSH_TOKEN = "savePushToken";
    static final String METHOD_IS_AGENT_ENABLED = "isAgentEnabled";
    static final String METHOD_SET_AGENT_ENABLED = "setAgentEnabled";
    static final String METHOD_GET_CONFIG_JSON = "getConfigJson";
    static final String METHOD_IS_APP_FOREGROUND = "isAppForeground";

    @Override
    public boolean onCreate() {
        return true;
    }

    private AgentConfigStore store() {
        Context context = getContext();
        if (context == null) {
            throw new IllegalStateException(
                "Credential storage context unavailable"
            );
        }
        // Construct per call so a transient migration failure can be retried
        // on the next request instead of sticking to a cached error state.
        return new AgentConfigStore(context);
    }

    @Override
    public Bundle call(String method, String arg, Bundle extras) {
        Bundle result = new Bundle();
        try {
            dispatch(result, method, arg);
        } catch (RuntimeException error) {
            String message = error.getMessage();
            result.putString(
                KEY_ERROR,
                message == null || message.trim().isEmpty()
                    ? "Credential storage unavailable"
                    : message
            );
        } catch (JSONException error) {
            result.putString(
                KEY_ERROR,
                "Credential storage payload is invalid"
            );
        }
        return result;
    }

    private void dispatch(Bundle result, String method, String arg)
        throws JSONException {
        String name = method == null ? "" : method;
        if (METHOD_IS_APP_FOREGROUND.equals(name)) {
            // This lives in the main provider so :agent can resynchronize
            // authoritative activity visibility after a process restart.
            result.putBoolean(
                KEY_VALUE,
                AgentAppVisibility.isMainForeground()
            );
            return;
        }
        AgentConfigStore current = store();
        switch (name) {
            case METHOD_READ_ALL_JSON:
                result.putString(KEY_VALUE, current.readAllJson());
                break;
            case METHOD_WRITE_ALL_JSON:
                current.writeAllJson(arg);
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_GET_VALUE:
                result.putString(KEY_VALUE, current.getValue(arg));
                break;
            case METHOD_SET_VALUES:
                current.setValues(
                    new JSONObject(arg == null || arg.trim().isEmpty() ? "{}" : arg)
                );
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_REMOVE_KEYS:
                current.removeKeys(parseStringList(arg));
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_GET_KEYS:
                result.putString(
                    KEY_VALUE,
                    new JSONArray(current.getKeys()).toString()
                );
                break;
            case METHOD_CLEAR:
                current.clear();
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_CLEAR_CREDENTIALS:
                current.clearCredentials();
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_IS_PROVISIONED:
                result.putBoolean(KEY_VALUE, current.isProvisioned());
                break;
            case METHOD_GET_DEVICE_ID:
                result.putString(KEY_VALUE, current.getDeviceId());
                break;
            case METHOD_GET_API_KEY:
                result.putString(KEY_VALUE, current.getApiKey());
                break;
            case METHOD_GET_SITE_ID:
                result.putString(KEY_VALUE, current.getSiteId());
                break;
            case METHOD_GET_BACKEND_URL:
                result.putString(KEY_VALUE, current.getBackendUrl());
                break;
            case METHOD_GET_DEVICE_NAME:
                result.putString(KEY_VALUE, current.getDeviceName());
                break;
            case METHOD_GET_DEVICE_TYPE:
                result.putString(KEY_VALUE, current.getDeviceType());
                break;
            case METHOD_GET_DEVICE_OS:
                result.putString(KEY_VALUE, current.getDeviceOs());
                break;
            case METHOD_HAS_PUSH_TOKEN:
                result.putBoolean(KEY_VALUE, current.hasPushToken());
                break;
            case METHOD_GET_PUSH_TOKEN:
                result.putString(KEY_VALUE, current.getPushToken());
                break;
            case METHOD_SAVE_PUSH_TOKEN:
                current.savePushToken(arg);
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_IS_AGENT_ENABLED:
                result.putBoolean(KEY_VALUE, current.isAgentEnabled());
                break;
            case METHOD_SET_AGENT_ENABLED:
                current.setAgentEnabled(
                    arg != null && parseBoolean(arg)
                );
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_GET_CONFIG_JSON:
                result.putString(KEY_VALUE, current.getConfigJson());
                break;
            default:
                result.putString(
                    KEY_ERROR,
                    "Unsupported credential store method: " + name
                );
        }
    }

    private static boolean parseBoolean(String value) {
        String normalized = value.trim();
        return "true".equalsIgnoreCase(normalized) || "1".equals(normalized);
    }

    private static List<String> parseStringList(String raw) throws JSONException {
        List<String> keys = new ArrayList<>();
        if (raw == null || raw.trim().isEmpty()) {
            return keys;
        }
        JSONArray array = new JSONArray(raw);
        for (int index = 0; index < array.length(); index++) {
            String key = array.optString(index, "");
            if (!key.isEmpty()) keys.add(key);
        }
        return keys;
    }

    @Override
    public Cursor query(
        Uri uri,
        String[] projection,
        String selection,
        String[] selectionArgs,
        String sortOrder
    ) {
        return null;
    }

    @Override
    public String getType(Uri uri) {
        return null;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public int update(
        Uri uri,
        ContentValues values,
        String selection,
        String[] selectionArgs
    ) {
        return 0;
    }
}
