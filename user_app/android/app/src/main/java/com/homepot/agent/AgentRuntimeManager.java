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
    private final List<Listener> listeners = new CopyOnWriteArrayList<>();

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
        if (!store.isProvisioned()) {
            return false;
        }
        // Fresh credentials written after a remote unpair mean the device was
        // re-enrolled; reset the stale unpaired flag before starting again.
        if (supervisor.isUnpaired()) {
            supervisor.clearUnpaired();
        }
        supervisor.start();
        return true;
    }

    void stop() {
        supervisor.stop();
    }

    void cleanup() {
        supervisor.stop();
        cleanupLocalState();
        notifyStatusChanged();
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
        String osDetails = store.getDeviceOs();
        if (osDetails == null || osDetails.trim().isEmpty()) {
            osDetails = "Android " + Build.VERSION.RELEASE;
        }
        return new AgentStatus(
            supervisor.getState(),
            supervisor.isRunning(),
            BuildConfig.VERSION_NAME,
            osDetails,
            supervisor.getLastHeartbeat(),
            supervisor.getLastBackendError(),
            supervisor.getRestartCount(),
            store.hasPushToken(),
            isIgnoringBatteryOptimizations(),
            store.isProvisioned(),
            store.getDeviceId(),
            store.getSiteId(),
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
        cleanupLocalState();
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
