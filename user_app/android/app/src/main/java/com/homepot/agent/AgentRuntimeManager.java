package com.homepot.agent;

import android.content.Context;
import android.os.Build;
import android.os.PowerManager;
import android.util.Log;
import java.io.File;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Process-wide owner of the embedded agent runtime and its status snapshot.
 *
 * <p>The foreground service and the Capacitor plugin share this manager so a
 * start, stop, cleanup, or status call always points at the same supervisor.
 */
final class AgentRuntimeManager implements AgentSupervisor.Listener {

    private static final String TAG = "HomepotAgentManager";

    interface Listener {
        void onStatusChanged(AgentStatus status);
        void onEvent(String event, String payloadJson);
        void onUnpaired();
    }

    interface CleanupCallback {
        void onComplete(boolean success, String errorMessage);
    }

    private static final long CLEANUP_SHUTDOWN_TIMEOUT_MS = 10_000L;

    private static volatile AgentRuntimeManager instance = null;

    static synchronized AgentRuntimeManager get(Context context) {
        if (instance == null) {
            instance = new AgentRuntimeManager(context.getApplicationContext());
        }
        return instance;
    }

    private final Context appContext;
    private final AgentConfigStore store;
    private final ScheduledExecutorService executor;
    private final PythonRuntimeHost host;
    private final AgentSupervisor supervisor;
    private final ApkUpdateManager apkUpdateManager;
    private final List<Listener> listeners = new CopyOnWriteArrayList<>();
    private final Object stateLock = new Object();
    private boolean cleaningUp = false;

    private AgentRuntimeManager(Context context) {
        this.appContext = context;
        this.store = new AgentConfigStore(appContext);
        this.executor = Executors.newSingleThreadScheduledExecutor(
            new ThreadFactory() {
                @Override
                public Thread newThread(Runnable runnable) {
                    Thread thread = new Thread(
                        runnable,
                        "homepot-agent-supervisor"
                    );
                    thread.setDaemon(true);
                    return thread;
                }
            }
        );
        this.host = new PythonRuntimeHost(appContext, store);
        this.apkUpdateManager = new ApkUpdateManager(appContext);
        this.apkUpdateManager.setListener((status, version, message) ->
            dispatchAppUpdateStatus(status, version, message)
        );
        ApkResultOutbox.flushAsync(appContext);
        AgentSupervisor.Scheduler scheduler = new AgentSupervisor.Scheduler() {
            @Override
            public void schedule(Runnable task, long delayMs) {
                if (executor.isShutdown()) {
                    return;
                }
                executor.schedule(
                    () -> {
                        try {
                            task.run();
                        } catch (Throwable error) {
                            Log.e(
                                TAG,
                                "Supervisor task failed: " + error.getMessage(),
                                error
                            );
                        }
                    },
                    Math.max(0L, delayMs),
                    TimeUnit.MILLISECONDS
                );
            }
        };
        this.supervisor = new AgentSupervisor(
            host,
            this,
            AgentSupervisor.Policy.defaults(),
            scheduler,
            System::currentTimeMillis
        );
    }

    AgentConfigStore getStore() {
        return store;
    }

    AgentSupervisor getSupervisor() {
        return supervisor;
    }

    boolean start() {
        synchronized (stateLock) {
            if (cleaningUp) {
                return false;
            }
            if (!store.isProvisioned()) {
                return false;
            }
            // Fresh credentials written after a remote unpair mean the device
            // was re-enrolled; reset the stale unpaired flag before starting.
            if (supervisor.isUnpaired()) {
                supervisor.clearUnpaired();
            }
            supervisor.start();
            AgentPushTokens.requestTokenAsync(appContext);
            return true;
        }
    }

    void stop() {
        supervisor.stop();
    }

    boolean isAgentEnabled() {
        try {
            return store.isAgentEnabled();
        } catch (RuntimeException error) {
            Log.w(TAG, "Unable to read agent enabled state: " + error.getMessage());
            return false;
        }
    }

    void setAgentEnabled(boolean enabled) {
        store.setAgentEnabled(enabled);
    }

    void setAgentEnabledBestEffort(boolean enabled) {
        try {
            store.setAgentEnabled(enabled);
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Unable to persist agent enabled state: " + error.getMessage()
            );
        }
    }

    void onPushWakeup() {
        supervisor.wake();
        dispatchEvent("pushWakeup", "{}");
    }

    void onPushTokenChanged(String token) {
        if (token == null || token.trim().isEmpty()) {
            return;
        }
        host.notifyPushTokenChanged(token);
        notifyStatusChanged();
    }

    void cleanup(CleanupCallback callback) {
        synchronized (stateLock) {
            if (cleaningUp) {
                if (callback != null) {
                    callback.onComplete(false, "Agent cleanup already in progress");
                }
                return;
            }
            cleaningUp = true;
        }
        setAgentEnabledBestEffort(false);
        supervisor.stop();
        executor.execute(() -> {
            boolean stopped = host.awaitStopped(CLEANUP_SHUTDOWN_TIMEOUT_MS);
            String errorMessage = null;
            if (stopped) {
                try {
                    cleanupLocalState();
                } catch (RuntimeException error) {
                    Log.w(
                        TAG,
                        "Credential cleanup failed: " + error.getMessage()
                    );
                    errorMessage = error.getMessage() != null
                        ? error.getMessage()
                        : "Unable to clear stored credentials";
                }
            } else {
                try {
                    // Revoke credentials even if the worker is still stuck,
                    // but do not delete state files it could recreate after
                    // cleanup.
                    store.clearCredentials();
                } catch (RuntimeException error) {
                    Log.w(
                        TAG,
                        "Credential cleanup failed: " + error.getMessage()
                    );
                }
                errorMessage = "Agent runtime did not stop within timeout";
            }
            notifyStatusChanged();
            synchronized (stateLock) {
                cleaningUp = false;
            }
            if (callback != null) {
                callback.onComplete(stopped && errorMessage == null, errorMessage);
            }
        });
    }

    boolean startApkUpdate(boolean rollback, String commandId) {
        return apkUpdateManager.start(rollback, commandId);
    }

    void onApkInstallFinished(int sessionId) {
        apkUpdateManager.onSessionFinished(sessionId);
    }

    void dispatchAppUpdateStatus(String status, String version, String message) {
        try {
            JSONObject payload = new JSONObject();
            payload.put("status", status == null ? "" : status);
            payload.put("version", version == null ? JSONObject.NULL : version);
            payload.put("message", message == null ? "" : message);
            dispatchEvent("appUpdateStatus", payload.toString());
        } catch (JSONException error) {
            Log.w(TAG, "Unable to encode app update status");
        }
    }

    boolean wake() {
        supervisor.wake();
        return true;
    }

    boolean isUnpaired() {
        return supervisor.isUnpaired();
    }

    boolean isRuntimeThreadAlive() {
        return host.isRuntimeThreadAlive();
    }

    void addListener(Listener listener) {
        if (listener != null && !listeners.contains(listener)) {
            listeners.add(listener);
        }
    }

    void removeListener(Listener listener) {
        listeners.remove(listener);
    }

    AgentStatus getStatus() {
        boolean pushAvailable = AgentPushTokens.isAvailable(appContext);
        String osDetails = "Android " + Build.VERSION.RELEASE;
        String state = supervisor.getState();
        boolean running = supervisor.isRunning();
        String lastError = supervisor.getLastBackendError();
        boolean pushTokenPresent = false;
        boolean provisioned = false;
        String deviceId = null;
        String siteId = null;
        try {
            String storedOs = store.getDeviceOs();
            if (storedOs != null && !storedOs.trim().isEmpty()) {
                osDetails = storedOs;
            }
            pushTokenPresent = store.hasPushToken();
            provisioned = store.isProvisioned();
            deviceId = store.getDeviceId();
            siteId = store.getSiteId();
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Credential storage unavailable: " + error.getMessage()
            );
            state = AgentSupervisor.STATE_ERROR;
            running = false;
            lastError =
                "Credential storage unavailable: " +
                (
                    error.getMessage() == null
                        ? "unknown error"
                        : error.getMessage()
                );
        }
        return new AgentStatus(
            state,
            running,
            BuildConfig.VERSION_NAME,
            osDetails,
            supervisor.getLastHeartbeat(),
            lastError,
            supervisor.getRestartCount(),
            pushTokenPresent,
            pushAvailable,
            pushAvailable
                ? AgentPushTokens.CHANNEL_FCM
                : AgentPushTokens.CHANNEL_UNAVAILABLE,
            !pushAvailable,
            isIgnoringBatteryOptimizations(),
            provisioned,
            deviceId,
            siteId,
            supervisor.isUnpaired(),
            AgentNotifications.canPostNotifications(appContext)
        );
    }

    private boolean isIgnoringBatteryOptimizations() {
        PowerManager powerManager = (PowerManager) appContext.getSystemService(
            Context.POWER_SERVICE
        );
        if (powerManager == null) {
            return false;
        }
        return powerManager.isIgnoringBatteryOptimizations(
            appContext.getPackageName()
        );
    }

    private void cleanupLocalState() {
        store.clearCredentials();
        ApkResultOutbox.clear(appContext);
        apkUpdateManager.resetAfterCleanup();
        deleteRuntimeState();
    }

    private void deleteRuntimeState() {
        File filesDir = appContext.getFilesDir();
        if (filesDir == null) {
            return;
        }
        String[] stateFiles = new String[] {
            ".agent_retry_queue.json",
            ".agent_submissions.jsonl",
            ".agent_restart_count",
            "clean-shutdown.marker",
            "submissions.jsonl",
        };
        for (String name : stateFiles) {
            deleteQuietly(new File(filesDir, name));
        }
        deleteTreeQuietly(new File(filesDir, "logs"));
    }

    private static void deleteQuietly(File file) {
        if (file.exists() && !file.delete()) {
            Log.w(TAG, "Could not delete runtime state file " + file.getName());
        }
    }

    private static void deleteTreeQuietly(File file) {
        if (!file.exists()) {
            return;
        }
        if (file.isDirectory()) {
            File[] children = file.listFiles();
            if (children != null) {
                for (File child : children) {
                    deleteTreeQuietly(child);
                }
            }
        }
        deleteQuietly(file);
    }

    private void notifyStatusChanged() {
        AgentStatus status = getStatus();
        for (Listener listener : listeners) {
            try {
                listener.onStatusChanged(status);
            } catch (Throwable error) {
                Log.w(TAG, "Status listener failed: " + error.getMessage());
            }
        }
    }

    private void dispatchEvent(String event, String payloadJson) {
        for (Listener listener : listeners) {
            try {
                listener.onEvent(event, payloadJson);
            } catch (Throwable error) {
                Log.w(TAG, "Event listener failed: " + error.getMessage());
            }
        }
    }

    @Override
    public void onStatusChanged() {
        notifyStatusChanged();
    }

    @Override
    public void onError(String message) {
        Log.w(TAG, message);
        notifyStatusChanged();
        dispatchEvent(
            "agentError",
            "{\"message\":\"" +
            AgentStatus.escape(message == null ? "" : message) +
            "\"}"
        );
    }

    @Override
    public void onUnpaired() {
        setAgentEnabledBestEffort(false);
        try {
            cleanupLocalState();
        } catch (RuntimeException error) {
            Log.w(TAG, "Credential cleanup failed: " + error.getMessage());
        }
        notifyStatusChanged();
        for (Listener listener : listeners) {
            try {
                listener.onUnpaired();
            } catch (Throwable error) {
                Log.w(TAG, "Unpaired listener failed: " + error.getMessage());
            }
        }
    }

    @Override
    public void onEvent(String event, String payloadJson) {
        dispatchEvent(event, payloadJson);
    }
}
