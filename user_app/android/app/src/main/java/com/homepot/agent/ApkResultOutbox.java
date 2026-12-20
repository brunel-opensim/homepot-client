package com.homepot.agent;

import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Durable outbox for terminal APK install command results.
 *
 * <p>The install result receiver can run after a replacement APK is installed
 * and the app process is torn down, or while the device is offline. Entries
 * are persisted synchronously before returning from the broadcast, then
 * delivered off the main thread with JobScheduler retries across process
 * restarts and reboots. Command results contain no credentials; auth headers
 * are read from the Keystore-backed store only inside the background writer.
 */
final class ApkResultOutbox {

    static final int JOB_ID = 4208;
    private static final String PREFS_NAME = "homepot_apk_result_outbox";
    private static final String KEY_ENTRIES = "entries";
    private static final String TAG = "HomepotApkResult";
    private static final long MAX_RETRY_AGE_MS = 7L * 24 * 60 * 60 * 1000;
    private static final Object LOCK = new Object();
    private static final Object FLUSH_LOCK = new Object();
    private static final AtomicBoolean FLUSH_SCHEDULED = new AtomicBoolean(false);
    private static final ExecutorService EXECUTOR = Executors.newSingleThreadExecutor(
        new ThreadFactory() {
            @Override
            public Thread newThread(Runnable runnable) {
                Thread thread = new Thread(runnable, "homepot-apk-result");
                thread.setDaemon(true);
                return thread;
            }
        }
    );

    private ApkResultOutbox() {}

    /** Persist one terminal result synchronously and start background delivery. */
    static void enqueueAndFlush(
        Context context,
        String commandId,
        String status,
        String message,
        String version
    ) {
        if (commandId == null || commandId.trim().isEmpty()) return;
        if (status == null || status.trim().isEmpty()) return;
        Context appContext = context.getApplicationContext();
        synchronized (LOCK) {
            SharedPreferences prefs = prefs(appContext);
            JSONArray entries = readEntries(prefs);
            JSONArray next = new JSONArray();
            String normalizedId = commandId.trim();
            for (int index = 0; index < entries.length(); index++) {
                JSONObject item = entries.optJSONObject(index);
                if (
                    item != null &&
                    !normalizedId.equals(item.optString("commandId", ""))
                ) {
                    next.put(item);
                }
            }
            try {
                JSONObject entry = new JSONObject();
                entry.put("id", normalizedId + "-" + System.currentTimeMillis());
                entry.put("commandId", normalizedId);
                entry.put("status", status.trim());
                entry.put("message", message == null ? "" : message);
                entry.put("version", version == null ? JSONObject.NULL : version);
                entry.put("createdAt", System.currentTimeMillis());
                entry.put("attempts", 0);
                next.put(entry);
            } catch (JSONException error) {
                Log.w(TAG, "Unable to encode update result for retry");
                return;
            }
            // Commit synchronously: the process may be replaced immediately
            // after this broadcast returns for a successful APK install.
            prefs.edit().putString(KEY_ENTRIES, next.toString()).commit();
        }
        scheduleRetry(appContext);
        flushAsync(appContext);
    }

    /** Kick off background delivery for any queued results. */
    static void flushAsync(Context context) {
        final Context appContext = context.getApplicationContext();
        if (!FLUSH_SCHEDULED.compareAndSet(false, true)) {
            return;
        }
        EXECUTOR.execute(() -> {
            boolean pending;
            try {
                pending = flushBlocking(appContext);
            } catch (Throwable error) {
                Log.w(TAG, "Update result flush failed: " + error.getMessage());
                pending = true;
            } finally {
                FLUSH_SCHEDULED.set(false);
            }
            if (pending) {
                scheduleRetry(appContext);
            }
        });
    }

    /**
     * Attempt delivery of every queued result. Returns true when at least one
     * entry still needs a retry.
     */
    static boolean flushBlocking(Context context) {
        Context appContext = context.getApplicationContext();
        synchronized (FLUSH_LOCK) {
            JSONArray snapshot;
            synchronized (LOCK) {
                snapshot = readEntries(prefs(appContext));
            }
            if (snapshot.length() == 0) {
                return false;
            }
            String backendUrl;
            String deviceId;
            String apiKey;
            try {
                AgentConfigStore store = new AgentConfigStore(appContext);
                backendUrl = store.getBackendUrl();
                deviceId = store.getDeviceId();
                apiKey = store.getApiKey();
            } catch (RuntimeException error) {
                Log.w(TAG, "Update result credentials unavailable: " + error.getMessage());
                return true;
            }
            boolean credentialsPresent = (
                backendUrl != null &&
                !backendUrl.trim().isEmpty() &&
                deviceId != null &&
                !deviceId.trim().isEmpty() &&
                apiKey != null &&
                !apiKey.trim().isEmpty()
            );
            boolean pending = false;
            long now = System.currentTimeMillis();
            for (int index = 0; index < snapshot.length(); index++) {
                JSONObject entry = snapshot.optJSONObject(index);
                if (entry == null) continue;
                String entryId = entry.optString("id", "");
                long createdAt = entry.optLong("createdAt", now);
                if (entryId.isEmpty() || now - createdAt > MAX_RETRY_AGE_MS) {
                    removeEntry(appContext, entryId);
                    continue;
                }
                if (!credentialsPresent) {
                    pending = true;
                    continue;
                }
                DeliveryResult outcome;
                try {
                    outcome = deliver(appContext, entry, backendUrl, deviceId, apiKey);
                } catch (Exception error) {
                    Log.w(TAG, "Update result report failed: " + error.getMessage());
                    outcome = DeliveryResult.RETRY;
                }
                if (outcome == DeliveryResult.DELIVERED || outcome == DeliveryResult.PERMANENT_FAILURE) {
                    removeEntry(appContext, entryId);
                } else {
                    incrementAttempts(appContext, entryId);
                    pending = true;
                }
            }
            if (!pending) {
                synchronized (LOCK) {
                    pending = readEntries(prefs(appContext)).length() > 0;
                }
            }
            return pending;
        }
    }

    private enum DeliveryResult {
        DELIVERED,
        RETRY,
        PERMANENT_FAILURE,
    }

    private static DeliveryResult deliver(
        Context context,
        JSONObject entry,
        String backendUrl,
        String deviceId,
        String apiKey
    ) throws Exception {
        String commandId = entry.optString("commandId", "").trim();
        String status = entry.optString("status", "").trim();
        if (commandId.isEmpty() || status.isEmpty()) {
            return DeliveryResult.PERMANENT_FAILURE;
        }
        String encodedId = URLEncoder.encode(commandId, "UTF-8");
        String url = (
            backendUrl.trim().replaceAll("/+$", "") +
            "/api/v1/devices/" +
            encodedId +
            "/status"
        );
        JSONObject result = new JSONObject();
        result.put("message", entry.optString("message", ""));
        if (!entry.isNull("version")) {
            String version = entry.optString("version", "");
            if (!version.isEmpty()) result.put("version", version);
        }
        JSONObject body = new JSONObject();
        body.put("status", status);
        body.put("result", result);
        byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(url).openConnection();
            connection.setRequestMethod("PUT");
            connection.setDoOutput(true);
            connection.setConnectTimeout(15_000);
            connection.setReadTimeout(15_000);
            connection.setRequestProperty("Content-Type", "application/json");
            connection.setRequestProperty("X-Device-ID", deviceId);
            connection.setRequestProperty("X-API-Key", apiKey);
            connection.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream output = connection.getOutputStream()) {
                output.write(bytes);
            }
            int code = connection.getResponseCode();
            if (code >= 200 && code < 300) {
                return DeliveryResult.DELIVERED;
            }
            Log.w(TAG, "Update result report failed (HTTP " + code + ")");
            if (code == 408 || code == 425 || code == 429 || code >= 500) {
                return DeliveryResult.RETRY;
            }
            if (code >= 400 && code < 500) {
                return DeliveryResult.PERMANENT_FAILURE;
            }
            return DeliveryResult.RETRY;
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private static void removeEntry(Context context, String entryId) {
        if (entryId == null || entryId.isEmpty()) return;
        synchronized (LOCK) {
            SharedPreferences prefs = prefs(context);
            JSONArray entries = readEntries(prefs);
            JSONArray next = new JSONArray();
            for (int index = 0; index < entries.length(); index++) {
                JSONObject item = entries.optJSONObject(index);
                if (
                    item != null &&
                    !entryId.equals(item.optString("id", ""))
                ) {
                    next.put(item);
                }
            }
            prefs.edit().putString(KEY_ENTRIES, next.toString()).commit();
        }
    }

    private static void incrementAttempts(Context context, String entryId) {
        synchronized (LOCK) {
            SharedPreferences prefs = prefs(context);
            JSONArray entries = readEntries(prefs);
            for (int index = 0; index < entries.length(); index++) {
                JSONObject item = entries.optJSONObject(index);
                if (
                    item != null &&
                    entryId.equals(item.optString("id", ""))
                ) {
                    try {
                        item.put("attempts", item.optInt("attempts", 0) + 1);
                    } catch (JSONException ignored) {
                        // Existing JSON object keys remain writable.
                    }
                }
            }
            prefs.edit().putString(KEY_ENTRIES, entries.toString()).commit();
        }
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
    }

    private static JSONArray readEntries(SharedPreferences prefs) {
        String raw = prefs.getString(KEY_ENTRIES, "[]");
        try {
            return new JSONArray(raw == null ? "[]" : raw);
        } catch (JSONException error) {
            return new JSONArray();
        }
    }

    private static void scheduleRetry(Context context) {
        try {
            JobScheduler scheduler = context.getSystemService(JobScheduler.class);
            if (scheduler == null) return;
            if (scheduler.getPendingJob(JOB_ID) != null) return;
            JobInfo job = new JobInfo.Builder(
                JOB_ID,
                new ComponentName(context, ApkResultRetryService.class)
            )
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .setBackoffCriteria(30_000L, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                .build();
            scheduler.schedule(job);
        } catch (RuntimeException error) {
            Log.w(TAG, "Unable to schedule update result retry: " + error.getMessage());
        }
    }

    /** Remove every queued result (used when local credentials are cleared). */
    static void clear(Context context) {
        synchronized (LOCK) {
            prefs(context.getApplicationContext()).edit().clear().commit();
        }
        try {
            JobScheduler scheduler = context.getSystemService(JobScheduler.class);
            if (scheduler != null) scheduler.cancel(JOB_ID);
        } catch (RuntimeException ignored) {
            // Best-effort cancellation when teardown runs.
        }
    }
}
