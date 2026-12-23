package com.homepot.agent;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.util.Log;
import androidx.core.content.ContextCompat;
import java.io.File;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Owner of the embedded agent runtime and its status snapshot.
 *
 * <p>In the dedicated {@code :agent} process this owns the supervisor, Python
 * runtime host, and APK updater. In the main app process it is a proxy that
 * calls the non-exported control provider and receives status/event broadcasts,
 * so the WebView never loads or shares memory with Chaquopy/Python.
 */
final class AgentRuntimeManager implements AgentSupervisor.Listener {

    private static final String TAG = "HomepotAgentManager";

    static final String ACTION_AGENT_EVENT =
        "com.homepot.agent.action.AGENT_EVENT";
    private static final String EXTRA_KIND = "kind";
    private static final String EXTRA_STATUS_JSON = "status_json";
    private static final String EXTRA_EVENT = "event";
    private static final String EXTRA_PAYLOAD = "payload";
    private static final String KIND_STATUS = "status";
    private static final String KIND_EVENT = "event";
    private static final String KIND_UNPAIRED = "unpaired";

    interface Listener {
        void onStatusChanged(AgentStatus status);
        void onEvent(String event, String payloadJson);
        void onUnpaired();
    }

    interface CleanupCallback {
        void onComplete(boolean success, String errorMessage);
    }

    private static final int DEFAULT_SHUTDOWN_TIMEOUT_SECONDS = 30;
    private static final long SHUTDOWN_GRACE_MS = 5_000L;
    private static final long FORCE_STOP_WAIT_MS = 2_000L;
    private static final long CLEANUP_RESPONSE_BUFFER_MS = 5_000L;

    private static volatile AgentRuntimeManager instance = null;

    static synchronized AgentRuntimeManager get(Context context) {
        if (instance == null) {
            instance = new AgentRuntimeManager(context.getApplicationContext());
        }
        return instance;
    }

    private final Context appContext;
    private final AgentConfigStore store;
    private final boolean remote;
    private final ScheduledExecutorService executor;
    private final PythonRuntimeHost host;
    private final AgentSupervisor supervisor;
    private final AgentNetworkMonitor networkMonitor;
    private final ApkUpdateManager apkUpdateManager;
    private final List<Listener> listeners = new CopyOnWriteArrayList<>();
    private final Object stateLock = new Object();
    private final AtomicBoolean appForeground = new AtomicBoolean(false);
    private boolean cleaningUp = false;
    private BroadcastReceiver eventReceiver;
    private String lastLoggedLocalHealth = null;
    private String lastLoggedBackendReachability = null;

    private AgentRuntimeManager(Context context) {
        this.appContext = context;
        this.store = new AgentConfigStore(appContext);
        // The main UI process uses the proxy; the :agent process owns the
        // real supervisor, Python host, and APK updater.
        this.remote = !AgentProcess.isAgentProcess(appContext);
        if (remote) {
            this.executor = Executors.newSingleThreadScheduledExecutor(
                new ThreadFactory() {
                    @Override
                    public Thread newThread(Runnable runnable) {
                        Thread thread = new Thread(
                            runnable,
                            "homepot-agent-ipc"
                        );
                        thread.setDaemon(true);
                        return thread;
                    }
                }
            );
            this.host = null;
            this.supervisor = null;
            this.networkMonitor = null;
            this.apkUpdateManager = null;
            registerRemoteEventReceiver();
            return;
        }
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
        this.networkMonitor = new AgentNetworkMonitor(
            appContext,
            this::onNetworkAvailable
        );
    }

    /** Wake heartbeat/command polling when the default network is regained. */
    private void onNetworkAvailable() {
        if (remote) {
            return;
        }
        Log.i(TAG, "Default network available; waking agent runtime");
        wake();
    }

    private void registerRemoteEventReceiver() {
        BroadcastReceiver receiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                if (intent == null) return;
                String kind = intent.getStringExtra(EXTRA_KIND);
                if (KIND_STATUS.equals(kind)) {
                    String json = intent.getStringExtra(EXTRA_STATUS_JSON);
                    if (json == null) return;
                    try {
                        dispatchLocalStatus(
                            applyMainPushCapability(
                                AgentStatusJson.fromJson(json)
                            )
                        );
                    } catch (JSONException error) {
                        Log.w(TAG, "Invalid status broadcast payload");
                    }
                    return;
                }
                if (KIND_EVENT.equals(kind)) {
                    String event = intent.getStringExtra(EXTRA_EVENT);
                    String payload = intent.getStringExtra(EXTRA_PAYLOAD);
                    dispatchLocalEvent(
                        event == null ? "" : event,
                        payload == null ? "{}" : payload
                    );
                    return;
                }
                if (KIND_UNPAIRED.equals(kind)) {
                    dispatchLocalUnpaired();
                }
            }
        };
        eventReceiver = receiver;
        try {
            ContextCompat.registerReceiver(
                appContext,
                receiver,
                new IntentFilter(ACTION_AGENT_EVENT),
                ContextCompat.RECEIVER_NOT_EXPORTED
            );
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Unable to register agent event receiver: " +
                error.getMessage()
            );
        }
    }

    boolean isLocalProcess() {
        return !remote;
    }

    AgentConfigStore getStore() {
        return store;
    }

    AgentSupervisor getSupervisor() {
        return supervisor;
    }

    boolean start() {
        if (remote) {
            if (!store.isProvisioned()) return false;
            return AgentControlClient.booleanCall(
                appContext,
                AgentControlProvider.METHOD_START,
                null,
                null
            );
        }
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
            if (host != null) {
                host.setRestartReason(null);
            }
            if (networkMonitor != null) {
                networkMonitor.start();
            }
            supervisor.start();
            return true;
        }
    }

    void stop() {
        if (remote) {
            AgentControlClient.call(
                appContext,
                AgentControlProvider.METHOD_STOP,
                null,
                null
            );
            return;
        }
        if (networkMonitor != null) {
            networkMonitor.stop();
        }
        if (host != null) {
            host.setRestartReason(null);
        }
        supervisor.stop();
    }

    int shutdownTimeoutSeconds() {
        try {
            return Math.max(1, store.getShutdownTimeoutSeconds());
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Unable to read shutdown timeout: " + error.getMessage()
            );
            return DEFAULT_SHUTDOWN_TIMEOUT_SECONDS;
        }
    }

    /** Time to wait for the graceful final OFFLINE heartbeat before teardown. */
    long shutdownWaitTimeoutMs() {
        return shutdownTimeoutSeconds() * 1000L + SHUTDOWN_GRACE_MS;
    }

    /** Total cleanup wait including the bounded forced-interrupt follow-up. */
    long cleanupWaitTimeoutMs() {
        return shutdownWaitTimeoutMs() + FORCE_STOP_WAIT_MS;
    }

    /** Outer provider/plugin wait must exceed the cleanup budget. */
    long cleanupResponseTimeoutMs() {
        return cleanupWaitTimeoutMs() + CLEANUP_RESPONSE_BUFFER_MS;
    }

    boolean awaitRuntimeStopped(long timeoutMs) {
        if (remote) {
            return !isRuntimeThreadAlive();
        }
        return host != null && host.awaitStopped(timeoutMs);
    }

    void forceStopRuntime() {
        if (!remote && host != null) {
            host.forceStop();
        }
    }

    boolean stopAndWait(long timeoutMs) {
        if (remote) {
            stop();
            return !isRuntimeThreadAlive();
        }
        return supervisor != null && supervisor.stopAndWait(timeoutMs);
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
        if (remote) {
            dispatchLocalEvent("pushWakeup", "{}");
            final Context context = appContext;
            executor.execute(() ->
                AgentControlClient.callBestEffort(
                    context,
                    AgentControlProvider.METHOD_WAKE,
                    null,
                    null
                )
            );
            return;
        }
        supervisor.wake();
        dispatchEvent("pushWakeup", "{}");
    }

    void onPushTokenChanged(String token) {
        if (token == null || token.trim().isEmpty()) {
            return;
        }
        if (remote) {
            final Context context = appContext;
            final String value = token;
            executor.execute(() ->
                AgentControlClient.callBestEffort(
                    context,
                    AgentControlProvider.METHOD_PUSH_TOKEN_CHANGED,
                    value,
                    null
                )
            );
            return;
        }
        host.notifyPushTokenChanged(token);
        notifyStatusChanged();
    }

    void cleanup(CleanupCallback callback) {
        if (remote) {
            Thread worker = new Thread(
                () -> {
                    boolean success = false;
                    String errorMessage = null;
                    try {
                        AgentControlClient.call(
                            appContext,
                            AgentControlProvider.METHOD_CLEANUP,
                            null,
                            null
                        );
                        success = true;
                    } catch (RuntimeException error) {
                        errorMessage = error.getMessage();
                    }
                    if (callback != null) {
                        callback.onComplete(success, errorMessage);
                    }
                },
                "homepot-agent-cleanup"
            );
            worker.setDaemon(true);
            worker.start();
            return;
        }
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
        if (networkMonitor != null) {
            networkMonitor.stop();
        }
        if (host != null) {
            host.setRestartReason(null);
        }
        supervisor.stop();
        executor.execute(() -> {
            long stopWaitMs = shutdownWaitTimeoutMs();
            boolean stopped = host.awaitStopped(stopWaitMs);
            if (!stopped) {
                Log.w(
                    TAG,
                    "Agent runtime did not stop within " +
                    stopWaitMs +
                    "ms; forcing interrupt"
                );
                AppEventLog.warning(
                    appContext,
                    "service",
                    "Agent runtime did not stop within " +
                    stopWaitMs +
                    "ms; forcing cleanup"
                );
                host.forceStop();
                stopped = host.awaitStopped(FORCE_STOP_WAIT_MS);
            }
            String errorMessage = null;
            try {
                // Cleanup must complete within the bounded wait above even when
                // the runtime thread is stuck; credentials and state are
                // cleared after the forced interrupt attempt.
                cleanupLocalState();
            } catch (RuntimeException error) {
                Log.w(TAG, "Credential cleanup failed: " + error.getMessage());
                errorMessage = error.getMessage() != null
                    ? error.getMessage()
                    : "Unable to clear stored credentials";
            }
            if (!stopped) {
                Log.w(
                    TAG,
                    "Agent runtime thread remained alive after forced interrupt; " +
                    "credentials and local state cleared"
                );
            }
            notifyStatusChanged();
            synchronized (stateLock) {
                cleaningUp = false;
            }
            if (callback != null) {
                callback.onComplete(errorMessage == null, errorMessage);
            }
        });
    }

    boolean startApkUpdate(boolean rollback, String commandId) {
        if (remote) {
            Bundle extras = new Bundle();
            extras.putBoolean("rollback", rollback);
            extras.putString("command_id", commandId == null ? "" : commandId);
            return AgentControlClient.booleanCall(
                appContext,
                AgentControlProvider.METHOD_START_APK_UPDATE,
                null,
                extras
            );
        }
        return apkUpdateManager.start(rollback, commandId);
    }

    void onApkInstallFinished(int sessionId) {
        if (remote) {
            final Context context = appContext;
            final int finishedSessionId = sessionId;
            executor.execute(() -> {
                Bundle extras = new Bundle();
                extras.putInt("session_id", finishedSessionId);
                AgentControlClient.callBestEffort(
                    context,
                    AgentControlProvider.METHOD_ON_APK_FINISHED,
                    null,
                    extras
                );
            });
            return;
        }
        apkUpdateManager.onSessionFinished(sessionId);
    }

    void dispatchAppUpdateStatus(String status, String version, String message) {
        try {
            JSONObject payload = new JSONObject();
            payload.put("status", status == null ? "" : status);
            payload.put("version", version == null ? JSONObject.NULL : version);
            payload.put("message", message == null ? "" : message);
            if (remote) {
                dispatchLocalEvent("appUpdateStatus", payload.toString());
            } else {
                dispatchEvent("appUpdateStatus", payload.toString());
            }
        } catch (JSONException error) {
            Log.w(TAG, "Unable to encode app update status");
        }
    }

    boolean wake() {
        if (remote) {
            return AgentControlClient.booleanBestEffort(
                appContext,
                AgentControlProvider.METHOD_WAKE,
                null,
                null
            );
        }
        supervisor.wake();
        return true;
    }

    boolean isUnpaired() {
        if (remote) {
            return getStatus().unpaired;
        }
        return supervisor.isUnpaired();
    }

    boolean isRuntimeThreadAlive() {
        if (remote) {
            return AgentControlClient.booleanCall(
                appContext,
                AgentControlProvider.METHOD_RUNTIME_ALIVE,
                null,
                null
            );
        }
        return host.isRuntimeThreadAlive();
    }

    boolean isServiceRunning() {
        if (remote) {
            return AgentControlClient.booleanBestEffort(
                appContext,
                AgentControlProvider.METHOD_SERVICE_RUNNING,
                null,
                null
            );
        }
        return HomepotAgentService.isServiceRunning();
    }

    void setAppForeground(boolean visible) {
        appForeground.set(visible);
        if (remote) {
            AgentAppVisibility.setMainForeground(visible);
            final Context context = appContext;
            final boolean value = visible;
            executor.execute(() -> {
                Bundle extras = new Bundle();
                extras.putBoolean("visible", value);
                AgentControlClient.callBestEffort(
                    context,
                    AgentControlProvider.METHOD_SET_FOREGROUND,
                    null,
                    extras
                );
            });
        }
    }

    boolean isAppForeground() {
        if (!remote) {
            // :agent may have been recreated while the activity stayed
            // resumed, so prefer the authoritative main-process provider state.
            Boolean mainVisible = AgentAppVisibility.queryMainForeground(
                appContext
            );
            if (mainVisible != null) {
                appForeground.set(mainVisible);
                return mainVisible;
            }
        }
        return appForeground.get();
    }

    String pythonInfo() {
        if (remote) {
            try {
                Bundle result = AgentControlClient.call(
                    appContext,
                    AgentControlProvider.METHOD_PYTHON_INFO,
                    null,
                    null
                );
                return result.getString(
                    AgentControlProvider.KEY_VALUE,
                    "{}"
                );
            } catch (RuntimeException error) {
                throw new IllegalStateException(
                    "Embedded Python runtime verification failed: " +
                    error.getMessage(),
                    error
                );
            }
        }
        return AgentPython.runtimeInfo(appContext);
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
        if (remote) {
            try {
                Bundle result = AgentControlClient.call(
                    appContext,
                    AgentControlProvider.METHOD_STATUS,
                    null,
                    null
                );
                String json = result.getString(
                    AgentControlProvider.KEY_STATUS
                );
                if (json != null) {
                    return applyMainPushCapability(
                        AgentStatusJson.fromJson(json)
                    );
                }
            } catch (RuntimeException error) {
                Log.w(
                    TAG,
                    "Unable to read remote agent status: " +
                    error.getMessage()
                );
                return errorStatus(error.getMessage());
            } catch (JSONException error) {
                Log.w(TAG, "Invalid remote agent status payload");
                return errorStatus("Invalid agent status payload");
            }
            return errorStatus("Agent status unavailable");
        }
        // Firebase ownership stays in the main process; the proxy stamps
        // push capability onto status snapshots before exposing them.
        boolean pushAvailable = false;
        String osDetails = "Android " + Build.VERSION.RELEASE;
        String state = supervisor.getState();
        boolean running = supervisor.isRunning();
        String lastError = supervisor.getLastBackendError();
        String lastRuntimeError = supervisor.getLastRuntimeError();
        String lastHeartbeat = supervisor.getLastHeartbeat();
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
            lastRuntimeError =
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
            lastHeartbeat,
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
            AgentNotifications.canPostNotifications(appContext),
            ApkUpdateManager.rollbackUnsupportedReason(appContext) == null,
            AgentStatus.localHealth(state, lastRuntimeError),
            AgentStatus.backendReachability(
                state,
                lastError,
                lastHeartbeat
            ),
            lastRuntimeError
        );
    }

    private AgentStatus errorStatus(String detail) {
        return applyMainPushCapability(
            new AgentStatus(
                AgentSupervisor.STATE_ERROR,
                false,
                BuildConfig.VERSION_NAME,
                "Android " + Build.VERSION.RELEASE,
                null,
                detail == null || detail.trim().isEmpty()
                    ? "Agent service unavailable"
                    : detail,
                0,
                false,
                false,
                AgentPushTokens.CHANNEL_UNAVAILABLE,
                true,
                false,
                safeProvisioned(),
                null,
                null,
                false,
                AgentNotifications.canPostNotifications(appContext),
                ApkUpdateManager.rollbackUnsupportedReason(appContext) == null,
                AgentStatus.LOCAL_HEALTH_ERROR,
                AgentStatus.BACKEND_UNKNOWN,
                detail == null || detail.trim().isEmpty()
                    ? "Agent service unavailable"
                    : detail
            )
        );
    }

    /** Probe Firebase only in the main process and stamp status snapshots. */
    private AgentStatus applyMainPushCapability(AgentStatus status) {
        if (!remote) return status;
        boolean pushAvailable = AgentPushTokens.isAvailable(appContext);
        String channel = pushAvailable
            ? AgentPushTokens.CHANNEL_FCM
            : AgentPushTokens.CHANNEL_UNAVAILABLE;
        if (
            status.pushAvailable == pushAvailable &&
            status.pushChannel.equals(channel) &&
            status.pollingFallback == !pushAvailable
        ) {
            return status;
        }
        return new AgentStatus(
            status.state,
            status.running,
            status.runtimeVersion,
            status.osDetails,
            status.lastHeartbeat,
            status.lastBackendError,
            status.restartCount,
            status.pushTokenPresent,
            pushAvailable,
            channel,
            !pushAvailable,
            status.batteryOptimizationIgnored,
            status.provisioned,
            status.deviceId,
            status.siteId,
            status.unpaired,
            status.notificationPermission,
            status.rollbackSupported,
            status.localHealth,
            status.backendReachability,
            status.lastRuntimeError
        );
    }

    private boolean safeProvisioned() {
        try {
            return store.isProvisioned();
        } catch (RuntimeException error) {
            return false;
        }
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
            ".agent_command_journal.json",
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
        if (remote) return;
        AgentStatus status = getStatus();
        recordHealthTransition(status);
        dispatchLocalStatus(status);
        broadcastStatus(status);
    }

    /** Record local-health and backend-reachability changes for the Logs page. */
    private void recordHealthTransition(AgentStatus status) {
        if (
            status == null ||
            !status.provisioned ||
            status.unpaired ||
            AgentStatus.LOCAL_HEALTH_STOPPED.equals(status.localHealth)
        ) {
            lastLoggedLocalHealth = null;
            lastLoggedBackendReachability = null;
            return;
        }
        String localHealth = status.localHealth;
        String backend = status.backendReachability;
        if (
            lastLoggedBackendReachability != null &&
            !lastLoggedBackendReachability.equals(backend)
        ) {
            if (AgentStatus.BACKEND_UNREACHABLE.equals(backend)) {
                AppEventLog.warning(
                    appContext,
                    "connectivity",
                    "Backend unreachable; local agent " + localHealth
                );
            } else if (AgentStatus.BACKEND_ONLINE.equals(backend)) {
                AppEventLog.info(
                    appContext,
                    "connectivity",
                    "Backend reachable; local agent " + localHealth
                );
            }
        }
        if (
            lastLoggedLocalHealth != null &&
            !lastLoggedLocalHealth.equals(localHealth)
        ) {
            if (AgentStatus.LOCAL_HEALTH_HEALTHY.equals(localHealth)) {
                AppEventLog.info(
                    appContext,
                    "agent",
                    "Local agent healthy"
                );
            } else if (AgentStatus.LOCAL_HEALTH_ERROR.equals(localHealth)) {
                String detail = status.lastRuntimeError;
                AppEventLog.error(
                    appContext,
                    "agent",
                    detail == null || detail.trim().isEmpty()
                        ? "Local agent error"
                        : "Local agent error: " + detail
                );
            }
        }
        lastLoggedLocalHealth = localHealth;
        lastLoggedBackendReachability = backend;
    }

    private void dispatchLocalStatus(AgentStatus status) {
        for (Listener listener : listeners) {
            try {
                listener.onStatusChanged(status);
            } catch (Throwable error) {
                Log.w(TAG, "Status listener failed: " + error.getMessage());
            }
        }
    }

    private void dispatchEvent(String event, String payloadJson) {
        dispatchLocalEvent(event, payloadJson);
        broadcastEvent(event, payloadJson);
    }

    private void dispatchLocalEvent(String event, String payloadJson) {
        for (Listener listener : listeners) {
            try {
                listener.onEvent(event, payloadJson);
            } catch (Throwable error) {
                Log.w(TAG, "Event listener failed: " + error.getMessage());
            }
        }
    }

    private void dispatchLocalUnpaired() {
        for (Listener listener : listeners) {
            try {
                listener.onUnpaired();
            } catch (Throwable error) {
                Log.w(TAG, "Unpaired listener failed: " + error.getMessage());
            }
        }
    }

    private void broadcastStatus(AgentStatus status) {
        if (remote) return;
        Intent intent = new Intent(ACTION_AGENT_EVENT);
        intent.setPackage(appContext.getPackageName());
        intent.putExtra(EXTRA_KIND, KIND_STATUS);
        intent.putExtra(EXTRA_STATUS_JSON, status.toJson());
        sendEventBroadcast(intent);
    }

    private void broadcastEvent(String event, String payloadJson) {
        if (remote) return;
        Intent intent = new Intent(ACTION_AGENT_EVENT);
        intent.setPackage(appContext.getPackageName());
        intent.putExtra(EXTRA_KIND, KIND_EVENT);
        intent.putExtra(EXTRA_EVENT, event);
        intent.putExtra(EXTRA_PAYLOAD, payloadJson == null ? "{}" : payloadJson);
        sendEventBroadcast(intent);
    }

    private void broadcastUnpaired() {
        if (remote) return;
        Intent intent = new Intent(ACTION_AGENT_EVENT);
        intent.setPackage(appContext.getPackageName());
        intent.putExtra(EXTRA_KIND, KIND_UNPAIRED);
        sendEventBroadcast(intent);
    }

    private void sendEventBroadcast(Intent intent) {
        try {
            appContext.sendBroadcast(intent);
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Unable to broadcast agent event: " + error.getMessage()
            );
        }
    }

    @Override
    public void onStatusChanged() {
        notifyStatusChanged();
    }

    @Override
    public void onError(String message) {
        String detail = AgentStatus.sanitizeDetail(message);
        if (detail == null || detail.trim().isEmpty()) {
            detail = "Embedded agent reported an error";
        }
        Log.w(TAG, detail);
        if (host != null) {
            host.setRestartReason(detail);
        }
        AppEventLog.warning(appContext, "agent", detail);
        notifyStatusChanged();
        dispatchEvent(
            "agentError",
            "{\"message\":\"" + AgentStatus.escape(detail) + "\"}"
        );
    }

    @Override
    public void onUnpaired() {
        setAgentEnabledBestEffort(false);
        if (networkMonitor != null) {
            networkMonitor.stop();
        }
        if (host != null) {
            host.setRestartReason(null);
        }
        lastLoggedLocalHealth = null;
        lastLoggedBackendReachability = null;
        try {
            cleanupLocalState();
        } catch (RuntimeException error) {
            Log.w(TAG, "Credential cleanup failed: " + error.getMessage());
        }
        notifyStatusChanged();
        dispatchLocalUnpaired();
        broadcastUnpaired();
    }

    @Override
    public void onEvent(String event, String payloadJson) {
        if ("lifecycle_changed".equals(event)) {
            recordLifecycleEvent(payloadJson);
        }
        dispatchEvent(event, payloadJson);
    }

    private void recordLifecycleEvent(String payloadJson) {
        if (payloadJson == null || payloadJson.trim().isEmpty()) {
            return;
        }
        try {
            JSONObject payload = new JSONObject(payloadJson);
            if (!"running".equals(payload.optString("state", ""))) {
                return;
            }
            boolean unclean = payload.optBoolean("unclean_shutdown", false);
            String reason = payload.has("last_restart_reason") &&
                !payload.isNull("last_restart_reason")
                ? AgentStatus.sanitizeDetail(
                    payload.optString("last_restart_reason", null)
                )
                : null;
            int restartCount = payload.optInt("restart_count", -1);
            if (unclean) {
                String suffix = (
                        reason != null && !reason.trim().isEmpty()
                    )
                    ? ": " + reason
                    : "";
                AppEventLog.warning(
                    appContext,
                    "agent",
                    "Previous agent runtime ended unexpectedly; recovered with " +
                    "restart count " + restartCount + suffix
                );
            } else if (reason != null && !reason.trim().isEmpty()) {
                AppEventLog.info(
                    appContext,
                    "agent",
                    "Agent runtime restarted: " + reason
                );
            }
        } catch (JSONException error) {
            Log.w(TAG, "Invalid lifecycle payload: " + error.getMessage());
        }
    }
}
