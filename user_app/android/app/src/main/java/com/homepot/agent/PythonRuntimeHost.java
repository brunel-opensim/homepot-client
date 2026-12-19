package com.homepot.agent;

import android.content.Context;
import android.os.Build;
import android.util.Log;
import com.chaquo.python.PyObject;

/**
 * Hosts the embedded Python agent runtime on a managed background thread.
 *
 * <p>Chaquopy runs Python in the app process. The host configures the native
 * bridge seams from {@link AgentConfigStore}, installs a JSON event callback,
 * and runs {@code android_entry.run_runtime()} until it returns or fails.
 */
final class PythonRuntimeHost implements AgentSupervisor.RuntimeHost {

    private static final String TAG = "HomepotAgentRuntime";
    private static final long PREVIOUS_STOP_WAIT_MS = 10_000L;
    private static final long INTERRUPT_WAIT_MS = 2_000L;

    private final Context appContext;
    private final AgentConfigStore store;
    private final Object lock = new Object();

    private volatile Thread workerThread;
    private volatile PyObject entryModule;
    private volatile int activeGeneration = -1;
    private volatile boolean stopRequested = false;

    PythonRuntimeHost(Context context, AgentConfigStore store) {
        this.appContext = context.getApplicationContext();
        this.store = store;
    }

    @Override
    public void start(int generation, AgentSupervisor.RuntimeCallbacks callbacks) {
        Thread previous;
        synchronized (lock) {
            previous = workerThread;
            activeGeneration = generation;
            stopRequested = false;
        }
        Thread thread = new Thread(
            () -> runRuntime(generation, callbacks, previous),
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

    private void requestStop(boolean interrupt) {
        stopRequested = true;
        PyObject entry = entryModule;
        if (entry != null) {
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
                "homepot-agent-request-stop"
            );
            stopper.setDaemon(true);
            stopper.start();
        }
        if (interrupt) {
            Thread worker = workerThread;
            if (worker != null) {
                worker.interrupt();
            }
        }
    }

    private void runRuntime(
        int generation,
        AgentSupervisor.RuntimeCallbacks callbacks,
        Thread previous
    ) {
        try {
            if (previous != null && previous.isAlive()) {
                try {
                    previous.join(PREVIOUS_STOP_WAIT_MS);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                }
                if (previous.isAlive()) {
                    previous.interrupt();
                    try {
                        previous.join(INTERRUPT_WAIT_MS);
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                    }
                }
                if (previous.isAlive()) {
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
            if (stopRequested || activeGeneration != generation) {
                callbacks.onRuntimeEnded(generation, "stopped", null);
                return;
            }
            PyObject entry = HomepotAgentPlugin.ensureStarted(appContext)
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
                store.getConfigJson(),
                bridgeCallback,
                Build.VERSION.RELEASE
            );
            if (stopRequested || activeGeneration != generation) {
                callbacks.onRuntimeEnded(generation, "stopped", null);
                return;
            }
            String result = entry.callAttr("run_runtime").toString();
            callbacks.onRuntimeEnded(generation, result, null);
        } catch (Throwable error) {
            Log.e(TAG, "Embedded Python runtime failed", error);
            callbacks.onRuntimeEnded(generation, null, error);
        } finally {
            synchronized (lock) {
                if (workerThread == Thread.currentThread()) {
                    workerThread = null;
                    entryModule = null;
                }
            }
        }
    }

    /** Return true while the Python runtime worker thread is alive. */
    boolean isRuntimeThreadAlive() {
        Thread worker = workerThread;
        return worker != null && worker.isAlive();
    }
}
