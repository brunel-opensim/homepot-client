package com.homepot.agent;

import android.content.Context;
import android.os.Build;
import android.util.Log;
import com.chaquo.python.PyObject;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Hosts the embedded Python agent runtime on a managed background thread.
 *
 * <p>Chaquopy runs Python in the dedicated {@code :agent} process. The host
 * configures the native bridge seams from {@link AgentConfigStore}, installs a
 * JSON event callback, and runs {@code android_entry.run_runtime()} until it
 * returns or fails.
 */
final class PythonRuntimeHost implements AgentSupervisor.RuntimeHost {

    private static final String TAG = "HomepotAgentRuntime";
    private static final long PREVIOUS_STOP_WAIT_MS = 10_000L;
    private static final long INTERRUPT_WAIT_MS = 2_000L;

    private final Context appContext;
    private final AgentConfigStore store;
    private final Object lock = new Object();
    private final ExecutorService pushTokenForwarder =
        Executors.newSingleThreadExecutor(runnable -> {
            Thread thread = new Thread(runnable, "homepot-agent-push-token");
            thread.setDaemon(true);
            return thread;
        });

    private volatile Thread workerThread;
    private volatile Thread ownerThread;
    private volatile PyObject entryModule;
    private volatile int activeGeneration = -1;
    private boolean configuring = false;
    private volatile String pendingRestartReason;
    private final Set<Integer> stoppedGenerations = new HashSet<>();

    PythonRuntimeHost(Context context, AgentConfigStore store) {
        this.appContext = context.getApplicationContext();
        this.store = store;
    }

    @Override
    public void start(int generation, AgentSupervisor.RuntimeCallbacks callbacks) {
        Thread previousOwner;
        synchronized (lock) {
            activeGeneration = generation;
            stoppedGenerations.remove(generation);
            previousOwner = ownerThread;
        }
        Thread thread = new Thread(
            () -> runRuntime(generation, callbacks, previousOwner),
            "homepot-agent-runtime-" + generation
        );
        thread.setDaemon(true);
        synchronized (lock) {
            workerThread = thread;
        }
        thread.start();
    }

    @Override
    public void stop() {
        requestStop(false);
    }

    @Override
    public void forceStop() {
        requestStop(true);
    }

    /** Carry the last local restart reason into the next Python startup. */
    void setRestartReason(String reason) {
        this.pendingRestartReason = reason;
    }

    private String configWithRestartReason() {
        String configJson = store.getConfigJson();
        String reason = pendingRestartReason;
        if (reason == null || reason.trim().isEmpty()) {
            return configJson;
        }
        try {
            JSONObject overlay = new JSONObject(configJson);
            overlay.put("last_restart_reason", reason);
            return overlay.toString();
        } catch (JSONException error) {
            Log.w(
                TAG,
                "Unable to attach restart reason to config: " +
                error.getMessage()
            );
            return configJson;
        }
    }

    @Override
    public void wake() {
        PyObject entry = entryModule;
        if (entry == null) {
            return;
        }
        try {
            entry.callAttr("wake");
        } catch (Throwable error) {
            Log.w(TAG, "Forwarding wake to Python failed: " + error.getMessage());
        }
    }

    /** Forward a refreshed FCM token to an active Python runtime. */
    void notifyPushTokenChanged(String token) {
        if (token == null || token.trim().isEmpty()) {
            return;
        }
        synchronized (lock) {
            // During bridge configuration a token event could be wiped by the
            // upcoming reset; the persisted native value is loaded by
            // run_runtime instead, so skip forwarding while configuring.
            if (configuring || entryModule == null) {
                return;
            }
        }
        // A single worker preserves delivery order; each delivery reads the
        // latest persisted token so a delayed task cannot send an older value.
        pushTokenForwarder.execute(() -> {
            PyObject entry;
            synchronized (lock) {
                if (configuring) {
                    return;
                }
                entry = entryModule;
            }
            if (entry == null) {
                return;
            }
            String latest = store.getPushToken();
            if (latest == null || latest.trim().isEmpty()) {
                return;
            }
            String value = latest.trim();
            try {
                entry.callAttr("notify_push_token_changed", value);
            } catch (Throwable error) {
                Log.w(
                    TAG,
                    "Forwarding push token to Python failed: " +
                    error.getMessage()
                );
            }
        });
    }

    private void requestStop(boolean interrupt) {
        PyObject entry;
        int stoppedGeneration;
        boolean shouldNotify;
        synchronized (lock) {
            stoppedGeneration = activeGeneration;
            stoppedGenerations.add(stoppedGeneration);
            entry = entryModule;
            shouldNotify = !configuring && entry != null;
        }
        if (shouldNotify) {
            Thread stopper = new Thread(
                () -> {
                    try {
                        entry.callAttr("request_stop");
                    } catch (Throwable error) {
                        Log.w(
                            TAG,
                            "Requesting Python stop failed: " +
                            error.getMessage()
                        );
                    }
                },
                "homepot-agent-request-stop-" + stoppedGeneration
            );
            stopper.setDaemon(true);
            stopper.start();
        }
        if (interrupt) {
            Thread owner = ownerThread;
            Thread worker = workerThread;
            Thread target = owner != null && owner.isAlive() ? owner : worker;
            if (target != null && target.isAlive()) {
                target.interrupt();
            }
        }
    }

    private boolean isStopRequestedLocked(int generation) {
        return stoppedGenerations.contains(generation);
    }

    private void runRuntime(
        int generation,
        AgentSupervisor.RuntimeCallbacks callbacks,
        Thread previousOwner
    ) {
        try {
            if (previousOwner != null && previousOwner.isAlive()) {
                try {
                    previousOwner.join(PREVIOUS_STOP_WAIT_MS);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                }
                if (previousOwner.isAlive()) {
                    previousOwner.interrupt();
                    try {
                        previousOwner.join(INTERRUPT_WAIT_MS);
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                    }
                }
                if (previousOwner.isAlive()) {
                    callbacks.onRuntimeEnded(
                        generation,
                        null,
                        new IllegalStateException(
                            "Previous agent runtime did not stop"
                        )
                    );
                    return;
                }
            }
            synchronized (lock) {
                if (
                    isStopRequestedLocked(generation) ||
                    activeGeneration != generation
                ) {
                    callbacks.onRuntimeEnded(generation, "stopped", null);
                    return;
                }
                ownerThread = Thread.currentThread();
                configuring = true;
            }
            try {
                PyObject entry = AgentPython.ensureStarted(appContext)
                    .getModule("homepot.agent.android_entry");
                entryModule = entry;
                PythonBridgeCallback bridgeCallback = new PythonBridgeCallback(
                    appContext,
                    generation,
                    callbacks
                );
                entry.callAttr(
                    "configure_for_java",
                    store,
                    appContext.getFilesDir().getAbsolutePath(),
                    configWithRestartReason(),
                    bridgeCallback,
                    Build.VERSION.RELEASE
                );
                synchronized (lock) {
                    configuring = false;
                    if (
                        isStopRequestedLocked(generation) ||
                        activeGeneration != generation
                    ) {
                        callbacks.onRuntimeEnded(generation, "stopped", null);
                        return;
                    }
                }
                String result = entry.callAttr("run_runtime").toString();
                callbacks.onRuntimeEnded(generation, result, null);
            } catch (Throwable error) {
                Log.e(TAG, "Embedded Python runtime failed", error);
                callbacks.onRuntimeEnded(generation, null, error);
            }
        } finally {
            synchronized (lock) {
                configuring = false;
                if (ownerThread == Thread.currentThread()) {
                    ownerThread = null;
                    entryModule = null;
                }
                if (workerThread == Thread.currentThread()) {
                    workerThread = null;
                }
            }
        }
    }

    /** Return true while a Python runtime thread or startup waiter is alive. */
    boolean isRuntimeThreadAlive() {
        Thread owner = ownerThread;
        Thread worker = workerThread;
        return (
            (owner != null && owner.isAlive()) ||
            (worker != null && worker.isAlive())
        );
    }

    /** Wait up to ``timeoutMs`` for the Python-owning thread to exit. */
    @Override
    public boolean awaitStopped(long timeoutMs) {
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs);
        while (true) {
            Thread owner;
            Thread worker;
            synchronized (lock) {
                owner = ownerThread;
                worker = workerThread;
            }
            boolean ownerAlive = owner != null && owner.isAlive();
            boolean workerAlive = worker != null && worker.isAlive();
            if (!ownerAlive && !workerAlive) {
                return true;
            }
            long remainingNanos = deadline - System.nanoTime();
            if (remainingNanos <= 0L) {
                return false;
            }
            Thread target = ownerAlive ? owner : worker;
            long waitMs = Math.min(
                TimeUnit.NANOSECONDS.toMillis(remainingNanos),
                200L
            );
            try {
                target.join(Math.max(1L, waitMs));
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
    }
}
