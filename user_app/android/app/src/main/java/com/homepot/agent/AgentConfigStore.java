package com.homepot.agent;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import android.util.Log;
import java.nio.charset.StandardCharsets;
import java.security.Key;
import java.security.KeyStore;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Set;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * App-private native store shared by Capacitor and the embedded agent.
 *
 * <p>The store keeps the existing Capacitor Preferences key namespace
 * ({@code homepot_*} in {@code CapacitorStorage}) so onboarding and Python
 * credentials remain a single copy, but credential values are encrypted at
 * rest with an AES-GCM key held in Android Keystore. The stable
 * {@code agent_identity} value is not a credential and stays plaintext so a
 * UI credential clear cannot destroy it.
 */
public class AgentConfigStore {

    static final String PREFS_NAME = "CapacitorStorage";
    static final String KEY_PREFIX = "homepot_";
    static final String IDENTITY_KEY = "agent_identity";
    static final String CIPHER_PREFIX = "enc:v1:";
    static final String MIGRATION_VERSION_KEY = "__homepot_keystore_version";
    static final String ENABLED_KEY = "homepot_agent_enabled";
    private static final String MIGRATION_VERSION = "1";
    private static final String CONFIG_KEY = "homepot_agent_config";
    private static final String KEYSTORE_PROVIDER = "AndroidKeyStore";
    private static final String KEY_ALIAS = "homepot_agent_store_key";
    private static final String CIPHER_TRANSFORMATION = "AES/GCM/NoPadding";
    private static final String TAG = "HomepotConfigStore";
    private static final Object STORE_LOCK = new Object();
    private static final Object KEYSTORE_LOCK = new Object();
    private static final Set<String> MANAGED_LOGICAL_KEYS = new HashSet<>(
        Arrays.asList(
            "agent_enabled",
            "api_key",
            "backend_url",
            "device_id",
            "device_name",
            "device_token",
            "device_type",
            "enrollment_method",
            "fcm_token",
            "os_details",
            "push_token",
            "site_id",
            "tls_ca_cert",
            "tls_client_cert",
            "tls_client_key",
            "tls_verify",
            "agent_config"
        )
    );

    private final SharedPreferences preferences;
    private volatile RuntimeException migrationFailure;

    public AgentConfigStore(Context context) {
        this(
            context
                .getApplicationContext()
                .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        );
    }

    AgentConfigStore(SharedPreferences preferences) {
        this.preferences = preferences;
        try {
            migratePlaintextValues();
        } catch (RuntimeException error) {
            migrationFailure = error;
        }
    }

    /** Return all persisted values decrypted as a JSON object string. */
    public String readAllJson() {
        synchronized (STORE_LOCK) {
            ensureReady();
            JSONObject result = new JSONObject();
            Map<String, ?> all = preferences.getAll();
            for (Map.Entry<String, ?> entry : all.entrySet()) {
                Object value = entry.getValue();
                if (value == null) {
                    continue;
                }
                try {
                    String stored = String.valueOf(value);
                    result.put(
                        entry.getKey(),
                        decryptIfNeeded(entry.getKey(), stored)
                    );
                } catch (JSONException error) {
                    // JSON keys are strings; this should not occur.
                }
            }
            return result.toString();
        }
    }

    /** Replace the persisted map from a decrypted JSON object string. */
    public void writeAllJson(String json) {
        synchronized (STORE_LOCK) {
            ensureReady();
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
            Map<String, ?> snapshot = new HashMap<>(preferences.getAll());
            SharedPreferences.Editor editor = preferences.edit();
            editor.clear();
            Iterator<String> keys = values.keys();
            while (keys.hasNext()) {
                String key = keys.next();
                if (values.isNull(key)) {
                    continue;
                }
                String plaintext = String.valueOf(values.opt(key));
                editor.putString(key, encryptIfNeeded(key, plaintext));
            }
            editor.putString(MIGRATION_VERSION_KEY, MIGRATION_VERSION);
            commitOrThrow(
                editor,
                snapshot,
                "Unable to persist credential store"
            );
        }
    }

    /** Return one stored value decrypted, or null when the key is absent. */
    public String getValue(String key) {
        if (key == null || key.isEmpty()) {
            return null;
        }
        synchronized (STORE_LOCK) {
            ensureReady();
            Map<String, ?> all = preferences.getAll();
            Object value = all.get(key);
            if (value == null) {
                return null;
            }
            return decryptIfNeeded(key, String.valueOf(value));
        }
    }

    /** Store one or more plaintext values, encrypting them at rest. */
    public void setValues(JSONObject values) {
        if (values == null) {
            return;
        }
        synchronized (STORE_LOCK) {
            ensureReady();
            Map<String, ?> snapshot = new HashMap<>(preferences.getAll());
            SharedPreferences.Editor editor = preferences.edit();
            Iterator<String> keys = values.keys();
            while (keys.hasNext()) {
                String key = keys.next();
                if (values.isNull(key)) {
                    editor.remove(key);
                    continue;
                }
                String plaintext = String.valueOf(values.opt(key));
                editor.putString(key, encryptIfNeeded(key, plaintext));
            }
            commitOrThrow(
                editor,
                snapshot,
                "Unable to persist secure storage values"
            );
        }
    }

    /** Remove the given stored keys. */
    public void removeKeys(List<String> keys) {
        if (keys == null || keys.isEmpty()) {
            return;
        }
        synchronized (STORE_LOCK) {
            Map<String, ?> snapshot = new HashMap<>(preferences.getAll());
            SharedPreferences.Editor editor = preferences.edit();
            for (String key : keys) {
                if (
                    key != null &&
                    !key.isEmpty() &&
                    !MIGRATION_VERSION_KEY.equals(key)
                ) {
                    editor.remove(key);
                }
            }
            commitOrThrow(
                editor,
                snapshot,
                "Unable to remove secure storage keys"
            );
        }
    }

    /** Return a snapshot of every persisted key name. */
    public List<String> getKeys() {
        synchronized (STORE_LOCK) {
            return new ArrayList<>(preferences.getAll().keySet());
        }
    }

    /** Remove every persisted key. */
    public void clear() {
        synchronized (STORE_LOCK) {
            Map<String, ?> snapshot = new HashMap<>(preferences.getAll());
            SharedPreferences.Editor editor = preferences.edit();
            editor.clear();
            commitOrThrow(editor, snapshot, "Unable to clear credential store");
            retryMigrationAfterRemoval();
        }
    }

    /**
     * Remove stored credentials and local configuration while preserving the
     * stable {@code agent_identity} used before provisioning.
     */
    public void clearCredentials() {
        synchronized (STORE_LOCK) {
            Map<String, ?> snapshot = new HashMap<>(preferences.getAll());
            SharedPreferences.Editor editor = preferences.edit();
            for (String key : snapshot.keySet()) {
                if (
                    !IDENTITY_KEY.equals(normalizeKey(key)) &&
                    !MIGRATION_VERSION_KEY.equals(key)
                ) {
                    editor.remove(key);
                }
            }
            commitOrThrow(
                editor,
                snapshot,
                "Unable to clear stored credentials"
            );
            retryMigrationAfterRemoval();
        }
    }

    private void ensureReady() {
        RuntimeException failure = migrationFailure;
        if (failure != null) {
            throw new IllegalStateException(
                "Credential storage migration failed",
                failure
            );
        }
        if (
            !MIGRATION_VERSION.equals(
                preferences.getString(MIGRATION_VERSION_KEY, null)
            )
        ) {
            try {
                migratePlaintextValues();
            } catch (RuntimeException error) {
                migrationFailure = error;
                throw new IllegalStateException(
                    "Credential storage migration failed",
                    error
                );
            }
        }
        if (
            !MIGRATION_VERSION.equals(
                preferences.getString(MIGRATION_VERSION_KEY, null)
            )
        ) {
            throw new IllegalStateException(
                "Credential storage migration is not complete"
            );
        }
    }

    private void retryMigrationAfterRemoval() {
        try {
            migratePlaintextValues();
        } catch (RuntimeException error) {
            migrationFailure = error;
        }
    }

    private void migratePlaintextValues() {
        synchronized (STORE_LOCK) {
            if (
                MIGRATION_VERSION.equals(
                    preferences.getString(MIGRATION_VERSION_KEY, null)
                )
            ) {
                migrationFailure = null;
                return;
            }
            Map<String, ?> snapshot = new HashMap<>(preferences.getAll());
            SharedPreferences.Editor editor = preferences.edit();
            for (Map.Entry<String, ?> entry : snapshot.entrySet()) {
                Object value = entry.getValue();
                if (!(value instanceof String)) {
                    continue;
                }
                String key = entry.getKey();
                if (!isEncryptedKey(key)) {
                    continue;
                }
                editor.putString(key, encryptValue((String) value));
            }
            editor.putString(MIGRATION_VERSION_KEY, MIGRATION_VERSION);
            commitOrThrow(
                editor,
                snapshot,
                "Unable to persist encrypted credential store migration"
            );
            migrationFailure = null;
        }
    }

    private void commitOrThrow(
        SharedPreferences.Editor editor,
        Map<String, ?> snapshot,
        String message
    ) {
        if (!editor.commit()) {
            restoreSnapshot(snapshot);
            throw new IllegalStateException(message);
        }
    }

    private void restoreSnapshot(Map<String, ?> snapshot) {
        SharedPreferences.Editor rollback = preferences.edit();
        rollback.clear();
        for (Map.Entry<String, ?> entry : snapshot.entrySet()) {
            putStoredValue(rollback, entry.getKey(), entry.getValue());
        }
        rollback.commit();
    }

    private static void putStoredValue(
        SharedPreferences.Editor editor,
        String key,
        Object value
    ) {
        if (value instanceof String) {
            editor.putString(key, (String) value);
        } else if (value instanceof Boolean) {
            editor.putBoolean(key, (Boolean) value);
        } else if (value instanceof Integer) {
            editor.putInt(key, (Integer) value);
        } else if (value instanceof Long) {
            editor.putLong(key, (Long) value);
        } else if (value instanceof Float) {
            editor.putFloat(key, (Float) value);
        } else if (value instanceof Set) {
            Set<String> strings = new HashSet<>();
            for (Object item : (Set<?>) value) {
                if (item instanceof String) {
                    strings.add((String) item);
                }
            }
            editor.putStringSet(key, strings);
        }
    }

    private static boolean isEncryptedKey(String key) {
        if (key == null) {
            return false;
        }
        if (MIGRATION_VERSION_KEY.equals(key)) {
            return false;
        }
        if (IDENTITY_KEY.equals(normalizeKey(key))) {
            return false;
        }
        return (
            key.startsWith(KEY_PREFIX) ||
            MANAGED_LOGICAL_KEYS.contains(normalizeKey(key))
        );
    }

    private static String encryptIfNeeded(String key, String plaintext) {
        if (!isEncryptedKey(key)) {
            return plaintext;
        }
        return encryptValue(plaintext);
    }

    private String decryptIfNeeded(String key, String stored) {
        if (stored == null) {
            return null;
        }
        if (!isEncryptedKey(key)) {
            return stored;
        }
        if (
            !MIGRATION_VERSION.equals(
                preferences.getString(MIGRATION_VERSION_KEY, null)
            )
        ) {
            return stored;
        }
        if (!stored.startsWith(CIPHER_PREFIX)) {
            return stored;
        }
        return decryptValue(stored);
    }

    private static String encryptValue(String plaintext) {
        try {
            Cipher cipher = Cipher.getInstance(CIPHER_TRANSFORMATION);
            cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey());
            byte[] iv = cipher.getIV();
            byte[] encrypted = cipher.doFinal(
                plaintext.getBytes(StandardCharsets.UTF_8)
            );
            return (
                CIPHER_PREFIX +
                Base64.encodeToString(iv, Base64.NO_WRAP) +
                ":" +
                Base64.encodeToString(encrypted, Base64.NO_WRAP)
            );
        } catch (Exception error) {
            throw new IllegalStateException(
                "Unable to encrypt credential store value",
                error
            );
        }
    }

    private static String decryptValue(String stored) {
        try {
            String payload = stored.substring(CIPHER_PREFIX.length());
            String[] parts = payload.split(":", 2);
            if (parts.length != 2) {
                throw new IllegalArgumentException("Malformed encrypted value");
            }
            byte[] iv = Base64.decode(parts[0], Base64.NO_WRAP);
            byte[] encrypted = Base64.decode(parts[1], Base64.NO_WRAP);
            Cipher cipher = Cipher.getInstance(CIPHER_TRANSFORMATION);
            cipher.init(
                Cipher.DECRYPT_MODE,
                getExistingKey(),
                new GCMParameterSpec(128, iv)
            );
            return new String(
                cipher.doFinal(encrypted),
                StandardCharsets.UTF_8
            );
        } catch (Exception error) {
            throw new IllegalStateException(
                "Unable to decrypt credential store value",
                error
            );
        }
    }

    private static SecretKey getOrCreateKey() throws Exception {
        synchronized (KEYSTORE_LOCK) {
            KeyStore keyStore = KeyStore.getInstance(KEYSTORE_PROVIDER);
            keyStore.load(null);
            if (keyStore.containsAlias(KEY_ALIAS)) {
                Key existing = keyStore.getKey(KEY_ALIAS, null);
                if (existing instanceof SecretKey) {
                    return (SecretKey) existing;
                }
            }
            KeyGenerator generator = KeyGenerator.getInstance(
                KeyProperties.KEY_ALGORITHM_AES,
                KEYSTORE_PROVIDER
            );
            generator.init(
                new KeyGenParameterSpec.Builder(
                    KEY_ALIAS,
                    KeyProperties.PURPOSE_ENCRYPT |
                    KeyProperties.PURPOSE_DECRYPT
                )
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(
                        KeyProperties.ENCRYPTION_PADDING_NONE
                    )
                    .setKeySize(256)
                    .build()
            );
            return generator.generateKey();
        }
    }

    private static SecretKey getExistingKey() throws Exception {
        synchronized (KEYSTORE_LOCK) {
            KeyStore keyStore = KeyStore.getInstance(KEYSTORE_PROVIDER);
            keyStore.load(null);
            Key key = keyStore.getKey(KEY_ALIAS, null);
            if (key instanceof SecretKey) {
                return (SecretKey) key;
            }
            throw new IllegalStateException("Missing credential store key");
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
        synchronized (STORE_LOCK) {
            ensureReady();
            for (String candidate : candidates) {
                if (preferences.contains(candidate)) {
                    String value = preferences.getString(candidate, null);
                    if (value != null) {
                        return decryptIfNeeded(candidate, value);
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
        synchronized (STORE_LOCK) {
            ensureReady();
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
            Map<String, ?> snapshot = new HashMap<>(preferences.getAll());
            SharedPreferences.Editor editor = preferences.edit();
            editor.putString(targetKey, encryptIfNeeded(targetKey, value));
            commitOrThrow(
                editor,
                snapshot,
                "Unable to persist push token"
            );
        }
    }

    /** Return whether the operator enabled boot/auto-start for the agent. */
    public boolean isAgentEnabled() {
        synchronized (STORE_LOCK) {
            ensureReady();
            String raw = preferences.getString(ENABLED_KEY, null);
            if (raw == null) {
                return false;
            }
            String value = decryptIfNeeded(ENABLED_KEY, raw);
            return "true".equalsIgnoreCase(value) || "1".equals(value);
        }
    }

    /** Persist the operator's explicit agent enable/disable choice. */
    public void setAgentEnabled(boolean enabled) {
        synchronized (STORE_LOCK) {
            ensureReady();
            Map<String, ?> snapshot = new HashMap<>(preferences.getAll());
            SharedPreferences.Editor editor = preferences.edit();
            editor.putString(
                ENABLED_KEY,
                encryptIfNeeded(ENABLED_KEY, enabled ? "true" : "false")
            );
            commitOrThrow(
                editor,
                snapshot,
                "Unable to persist agent enabled state"
            );
        }
    }

    /** Return the optional native config overlay JSON, or an empty object. */
    public String getConfigJson() {
        synchronized (STORE_LOCK) {
            ensureReady();
            String raw = preferences.getString(CONFIG_KEY, null);
            if (raw == null || raw.trim().isEmpty()) {
                return "{}";
            }
            return decryptIfNeeded(CONFIG_KEY, raw);
        }
    }
}
