package com.homepot.agent;

import java.util.ArrayDeque;
import java.util.Deque;

/**
 * Crash-loop and hang supervisor for the embedded agent runtime.
 *
 * <p>Pure Java so the backoff, crash budget, intentional-stop, unpair, and
 * watchdog rules are covered by host-side JVM tests. The Android service wires
 * it to the Python runtime host and a scheduled executor.
 */
final class AgentSupervisor {

    static final String STATE_STOPPED = "stopped";
    static final String STATE_STARTING = "starting";
    static final String STATE_RUNNING = "running";
    static final String STATE_RECONNECTING = "reconnecting";
    static final String STATE_ERROR = "error";

    interface Clock {
        long now();
    }

    interface Scheduler {
        void schedule(Runnable task, long delayMs);
    }

    interface RuntimeHost {
        void start(int generation, RuntimeCallbacks callbacks);
        void stop();
        void forceStop();
        void wake();

        /** Wait up to ``timeoutMs`` for the runtime host to finish stopping. */
        boolean awaitStopped(long timeoutMs);
    }

    interface RuntimeCallbacks {
        void onRuntimeRunning(int generation);
        void onRuntimeAlive(int generation);
        void onStatusEvent(
            int generation,
            String status,
            String timestamp,
            String error
        );
        void onBridgeActivity(int generation);
        void onBridgeEvent(int generation, String event, String payloadJson);
        void onRuntimeEnded(
            int generation,
            String lifecycleResult,
            Throwable error
        );
    }

    interface Listener {
        void onStatusChanged();
        void onError(String message);
        void onUnpaired();
        void onEvent(String event, String payloadJson);
    }

    static final class Policy {
        final int maxRestarts;
        final long windowMs;
        final long[] backoffMs;
        final long stableOnlineMs;
        final long hangTimeoutMs;
        final long watchdogIntervalMs;
        final long restartRequestedDelayMs;
        final long crashLoopCooldownMs;

        Policy(
            int maxRestarts,
            long windowMs,
            long[] backoffMs,
            long stableOnlineMs,
            long hangTimeoutMs,
            long watchdogIntervalMs,
            long restartRequestedDelayMs
        ) {
            this(
                maxRestarts,
                windowMs,
                backoffMs,
                stableOnlineMs,
                hangTimeoutMs,
                watchdogIntervalMs,
                restartRequestedDelayMs,
                10 * 60 * 1000L
            );
        }

        Policy(
            int maxRestarts,
            long windowMs,
            long[] backoffMs,
            long stableOnlineMs,
            long hangTimeoutMs,
            long watchdogIntervalMs,
            long restartRequestedDelayMs,
            long crashLoopCooldownMs
        ) {
            this.maxRestarts = maxRestarts;
            this.windowMs = windowMs;
            this.backoffMs = backoffMs.clone();
            this.stableOnlineMs = stableOnlineMs;
            this.hangTimeoutMs = hangTimeoutMs;
            this.watchdogIntervalMs = watchdogIntervalMs;
            this.restartRequestedDelayMs = restartRequestedDelayMs;
            this.crashLoopCooldownMs = crashLoopCooldownMs;
        }

        static Policy defaults() {
            return new Policy(
                4,
                5 * 60 * 1000L,
                new long[] { 2_000L, 5_000L, 15_000L, 30_000L },
                5 * 60 * 1000L,
                90_000L,
                5_000L,
                250L,
                10 * 60 * 1000L
            );
        }
    }

    private final Object lock = new Object();
    private final RuntimeHost host;
    private final Listener listener;
    private final Policy policy;
    private final Scheduler scheduler;
    private final Clock clock;

    private String state = STATE_STOPPED;
    private boolean intentionalStop = false;
    private boolean unpaired = false;
    private int generation = 0;
    private int restartCount = 0;
    private int consecutiveCrashes = 0;
    private long runtimeStartMs = 0L;
    private long lastActivityMs = 0L;
    private String lastHeartbeat = null;
    private String lastBackendError = null;
    private String lastRuntimeError = null;
    private final Deque<Long> restartTimestamps = new ArrayDeque<>();

    AgentSupervisor(
        RuntimeHost host,
        Listener listener,
        Policy policy,
        Scheduler scheduler,
        Clock clock
    ) {
        this.host = host;
        this.listener = listener;
        this.policy = policy;
        this.scheduler = scheduler;
        this.clock = clock;
    }

    /** Start only when credentials exist and the device is not unpaired. */
    static boolean isStartAllowed(boolean provisioned, boolean unpaired) {
        return provisioned && !unpaired;
    }

    private static boolean isActiveState(String state) {
        return (
            STATE_STARTING.equals(state) ||
            STATE_RUNNING.equals(state) ||
            STATE_RECONNECTING.equals(state)
        );
    }

    /** Manual start with a fresh crash budget. */
    void start() {
        synchronized (lock) {
            if (isActiveState(state)) {
                return;
            }
            intentionalStop = false;
            unpaired = false;
            restartTimestamps.clear();
            consecutiveCrashes = 0;
            restartCount = 0;
            lastHeartbeat = null;
            lastBackendError = null;
            lastRuntimeError = null;
            int nextGeneration = ++generation;
            state = STATE_STARTING;
            runtimeStartMs = clock.now();
            lastActivityMs = runtimeStartMs;
            listener.onStatusChanged();
            scheduler.schedule(
                () -> launchIfCurrent(nextGeneration),
                0L
            );
        }
    }

    /** Intentional stop (plugin stop, cleanup, or service destruction). */
    void stop() {
        synchronized (lock) {
            intentionalStop = true;
            generation++;
            state = STATE_STOPPED;
            lastBackendError = null;
            lastRuntimeError = null;
            listener.onStatusChanged();
        }
        host.stop();
    }

    /**
     * Intentional stop that waits for the runtime host to finish gracefully.
     *
     * <p>Returns true when the runtime finished within ``timeoutMs``. The
     * Android foreground service uses this grace window so the Python agent
     * can send its final OFFLINE heartbeat before the service is destroyed.
     */
    boolean stopAndWait(long timeoutMs) {
        synchronized (lock) {
            intentionalStop = true;
            generation++;
            state = STATE_STOPPED;
            lastBackendError = null;
            lastRuntimeError = null;
            listener.onStatusChanged();
        }
        host.stop();
        return host.awaitStopped(timeoutMs);
    }

    /** Wake the command poller from a native FCM/manual refresh action. */
    void wake() {
        host.wake();
    }

    boolean isStartAllowed() {
        synchronized (lock) {
            return !unpaired;
        }
    }

    void clearUnpaired() {
        synchronized (lock) {
            unpaired = false;
        }
    }

    private void launchIfCurrent(int targetGeneration) {
        RuntimeCallbacks callbacks = new RuntimeCallbacks() {
            @Override
            public void onRuntimeRunning(int generation) {
                handleRuntimeRunning(generation);
            }

            @Override
            public void onRuntimeAlive(int generation) {
                handleRuntimeAlive(generation);
            }

            @Override
            public void onStatusEvent(
                int generation,
                String status,
                String timestamp,
                String error
            ) {
                handleStatusEvent(generation, status, timestamp, error);
            }

            @Override
            public void onBridgeActivity(int generation) {
                handleBridgeActivity(generation);
            }

            @Override
            public void onBridgeEvent(
                int generation,
                String event,
                String payloadJson
            ) {
                handleBridgeEvent(generation, event, payloadJson);
            }

            @Override
            public void onRuntimeEnded(
                int generation,
                String lifecycleResult,
                Throwable error
            ) {
                handleRuntimeEnded(generation, lifecycleResult, error);
            }
        };
        synchronized (lock) {
            if (targetGeneration != generation || intentionalStop) {
                return;
            }
            state = STATE_STARTING;
            runtimeStartMs = clock.now();
            lastActivityMs = runtimeStartMs;
            // A new runtime must confirm backend reachability with a fresh
            // heartbeat before the UI labels the backend reachable.
            lastHeartbeat = null;
            listener.onStatusChanged();
            scheduleWatchdog(targetGeneration);
            // Keep host startup inside the supervisor lock so an intentional
            // stop cannot slip between the generation check and host.start().
            try {
                host.start(targetGeneration, callbacks);
            } catch (Throwable error) {
                handleRuntimeEnded(targetGeneration, null, error);
            }
        }
    }

    private void scheduleWatchdog(final int targetGeneration) {
        scheduler.schedule(
            () -> {
                boolean reschedule = false;
                synchronized (lock) {
                    if (
                        targetGeneration != generation ||
                        !isActiveState(state)
                    ) {
                        return;
                    }
                    long now = clock.now();
                    if (now - lastActivityMs > policy.hangTimeoutMs) {
                        handleHangLocked(now);
                        return;
                    }
                    reschedule = true;
                }
                if (reschedule) {
                    scheduleWatchdog(targetGeneration);
                }
            },
            policy.watchdogIntervalMs
        );
    }

    private void handleRuntimeRunning(int targetGeneration) {
        synchronized (lock) {
            if (targetGeneration != generation || intentionalStop) {
                return;
            }
            lastActivityMs = clock.now();
            if (!STATE_RUNNING.equals(state)) {
                state = STATE_RUNNING;
                listener.onStatusChanged();
            }
        }
    }

    private void handleRuntimeAlive(int targetGeneration) {
        synchronized (lock) {
            if (targetGeneration != generation || intentionalStop) {
                return;
            }
            lastActivityMs = clock.now();
        }
    }

    private void handleStatusEvent(
        int targetGeneration,
        String status,
        String timestamp,
        String error
    ) {
        synchronized (lock) {
            if (targetGeneration != generation) {
                return;
            }
            lastActivityMs = clock.now();
            boolean changed = false;
            if ("ONLINE".equals(status)) {
                if (
                    timestamp != null &&
                    !timestamp.isEmpty() &&
                    !timestamp.equals(lastHeartbeat)
                ) {
                    lastHeartbeat = timestamp;
                    changed = true;
                }
                if (lastBackendError != null) {
                    lastBackendError = null;
                    changed = true;
                }
                if (
                    !intentionalStop &&
                    !STATE_RUNNING.equals(state) &&
                    !STATE_STOPPED.equals(state) &&
                    !STATE_ERROR.equals(state)
                ) {
                    state = STATE_RUNNING;
                    changed = true;
                }
            } else if ("OFFLINE".equals(status)) {
                String message = (
                    error != null && !error.isEmpty()
                        ? error
                        : "Backend unreachable"
                );
                if (!message.equals(lastBackendError)) {
                    lastBackendError = message;
                    changed = true;
                }
                if (
                    !intentionalStop &&
                    (STATE_RUNNING.equals(state) ||
                        STATE_STARTING.equals(state))
                ) {
                    state = STATE_RECONNECTING;
                    changed = true;
                }
            }
            if (changed) {
                listener.onStatusChanged();
            }
        }
    }

    private void handleBridgeActivity(int targetGeneration) {
        synchronized (lock) {
            if (targetGeneration != generation || intentionalStop) {
                return;
            }
            lastActivityMs = clock.now();
        }
    }

    private void handleBridgeEvent(
        int targetGeneration,
        String event,
        String payloadJson
    ) {
        synchronized (lock) {
            if (targetGeneration != generation || intentionalStop) {
                return;
            }
            lastActivityMs = clock.now();
        }
        listener.onEvent(event, payloadJson);
    }

    private void handleRuntimeEnded(
        int targetGeneration,
        String lifecycleResult,
        Throwable error
    ) {
        synchronized (lock) {
            if (targetGeneration != generation) {
                return;
            }
            if ("unpaired".equals(lifecycleResult)) {
                intentionalStop = true;
                unpaired = true;
                state = STATE_STOPPED;
                lastBackendError = null;
                lastRuntimeError = null;
                listener.onStatusChanged();
                listener.onUnpaired();
                return;
            }
            if (intentionalStop) {
                if (!STATE_STOPPED.equals(state)) {
                    state = STATE_STOPPED;
                    listener.onStatusChanged();
                }
                return;
            }
            if ("restart_requested".equals(lifecycleResult)) {
                restartTimestamps.clear();
                consecutiveCrashes = 0;
                restartCount++;
                lastBackendError = null;
                lastRuntimeError = "Agent restart requested";
                state = STATE_RECONNECTING;
                listener.onError(
                    "Agent restart requested; restarting in " +
                    policy.restartRequestedDelayMs +
                    "ms"
                );
                listener.onStatusChanged();
                scheduleRestartLocked(policy.restartRequestedDelayMs);
                return;
            }
            // An unsolicited "stopped" result means a background task ended
            // the runtime (run_agent catches task exceptions and still
            // returns stopped). Intentional stops were handled above; treat
            // this as an unexpected exit and recover through the crash path.
            String message = "Agent runtime exited unexpectedly";
            if (
                error != null &&
                error.getMessage() != null &&
                !error.getMessage().trim().isEmpty()
            ) {
                message = error.getMessage();
            }
            handleCrashLocked(message);
        }
    }

    private void handleHangLocked(long now) {
        String message =
            "Agent runtime hung: no activity for " +
            (now - lastActivityMs) +
            "ms";
        // Invalidate the stalled runtime's callbacks before forcing it down.
        generation++;
        host.forceStop();
        if (intentionalStop) {
            return;
        }
        handleCrashLocked(message);
    }

    private void handleCrashLocked(String message) {
        long now = clock.now();
        long runDuration = now - runtimeStartMs;
        if (runDuration >= policy.stableOnlineMs) {
            consecutiveCrashes = 0;
            restartTimestamps.clear();
        }
        while (
            !restartTimestamps.isEmpty() &&
            now - restartTimestamps.peekFirst() >= policy.windowMs
        ) {
            restartTimestamps.removeFirst();
        }
        if (restartTimestamps.size() >= policy.maxRestarts) {
            state = STATE_ERROR;
            lastRuntimeError = message;
            listener.onError(
                "Agent crash loop limit reached; retrying after cooldown " +
                policy.crashLoopCooldownMs +
                "ms: " +
                message
            );
            listener.onStatusChanged();
            scheduleCrashLoopCooldownLocked();
            return;
        }
        int delayIndex = Math.min(
            consecutiveCrashes,
            policy.backoffMs.length - 1
        );
        long delayMs = policy.backoffMs.length == 0
            ? 0L
            : policy.backoffMs[delayIndex];
        consecutiveCrashes++;
        restartTimestamps.addLast(now);
        restartCount++;
        lastRuntimeError = message;
        state = STATE_RECONNECTING;
        listener.onError(
            "Agent runtime ended unexpectedly; restarting in " +
            delayMs +
            "ms: " +
            message
        );
        listener.onStatusChanged();
        scheduleRestartLocked(delayMs);
    }

    private void scheduleRestartLocked(long delayMs) {
        int nextGeneration = ++generation;
        scheduler.schedule(
            () -> launchIfCurrent(nextGeneration),
            Math.max(0L, delayMs)
        );
    }

    private void scheduleCrashLoopCooldownLocked() {
        final int cooldownGeneration = ++generation;
        scheduler.schedule(
            () -> {
                synchronized (lock) {
                    if (
                        cooldownGeneration != generation ||
                        intentionalStop ||
                        unpaired
                    ) {
                        return;
                    }
                    // Reset the crash budget so a persistent runtime failure
                    // gets a fresh bounded retry cycle after the cooldown.
                    restartTimestamps.clear();
                    consecutiveCrashes = 0;
                    restartCount++;
                    listener.onEvent(
                        "agentRetryAfterCooldown",
                        "{}"
                    );
                    launchIfCurrent(cooldownGeneration);
                }
            },
            Math.max(0L, policy.crashLoopCooldownMs)
        );
    }

    String getState() {
        synchronized (lock) {
            return state;
        }
    }

    boolean isRunning() {
        synchronized (lock) {
            return isActiveState(state);
        }
    }

    int getRestartCount() {
        synchronized (lock) {
            return restartCount;
        }
    }

    String getLastHeartbeat() {
        synchronized (lock) {
            return lastHeartbeat;
        }
    }

    String getLastBackendError() {
        synchronized (lock) {
            return lastBackendError;
        }
    }

    String getLastRuntimeError() {
        synchronized (lock) {
            return lastRuntimeError;
        }
    }

    boolean isUnpaired() {
        synchronized (lock) {
            return unpaired;
        }
    }

    boolean isIntentionalStop() {
        synchronized (lock) {
            return intentionalStop;
        }
    }
}
