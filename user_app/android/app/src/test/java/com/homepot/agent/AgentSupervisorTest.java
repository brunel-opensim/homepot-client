package com.homepot.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.util.ArrayList;
import java.util.List;
import org.junit.Test;

/** Host-side tests for Android agent supervision rules. */
public class AgentSupervisorTest {

    private static final class FakeClock implements AgentSupervisor.Clock {
        long now = 0L;

        @Override
        public long now() {
            return now;
        }
    }

    private static final class Task {

        final Runnable runnable;
        final long delayMs;

        Task(Runnable runnable, long delayMs) {
            this.runnable = runnable;
            this.delayMs = delayMs;
        }
    }

    private static final class FakeScheduler implements AgentSupervisor.Scheduler {

        final List<Task> tasks = new ArrayList<>();

        @Override
        public void schedule(Runnable task, long delayMs) {
            tasks.add(new Task(task, delayMs));
        }

        long lastDelay() {
            assertFalse("No task scheduled", tasks.isEmpty());
            return tasks.get(tasks.size() - 1).delayMs;
        }

        void runDelay(long delayMs) {
            for (int i = tasks.size() - 1; i >= 0; i--) {
                if (tasks.get(i).delayMs == delayMs) {
                    Task task = tasks.remove(i);
                    task.runnable.run();
                    return;
                }
            }
            throw new AssertionError("No scheduled task with delay " + delayMs);
        }
    }

    private static final class FakeHost
        implements AgentSupervisor.RuntimeHost {

        int starts = 0;
        int stops = 0;
        int forceStops = 0;
        int wakes = 0;
        int awaitStops = 0;
        long lastAwaitTimeoutMs = -1L;
        boolean awaitStoppedResult = true;
        int lastGeneration = -1;
        AgentSupervisor.RuntimeCallbacks callbacks;

        @Override
        public void start(
            int generation,
            AgentSupervisor.RuntimeCallbacks callbacks
        ) {
            starts++;
            lastGeneration = generation;
            this.callbacks = callbacks;
        }

        @Override
        public void stop() {
            stops++;
        }

        @Override
        public void forceStop() {
            forceStops++;
        }

        @Override
        public void wake() {
            wakes++;
        }

        @Override
        public boolean awaitStopped(long timeoutMs) {
            awaitStops++;
            lastAwaitTimeoutMs = timeoutMs;
            return awaitStoppedResult;
        }
    }

    private static final class FakeListener implements AgentSupervisor.Listener {

        int statusChanges = 0;
        int unpairedCount = 0;
        final List<String> errors = new ArrayList<>();
        final List<String> events = new ArrayList<>();

        @Override
        public void onStatusChanged() {
            statusChanges++;
        }

        @Override
        public void onError(String message) {
            errors.add(message);
        }

        @Override
        public void onUnpaired() {
            unpairedCount++;
        }

        @Override
        public void onEvent(String event, String payloadJson) {
            events.add(event);
        }
    }

    private final FakeClock clock = new FakeClock();
    private final FakeScheduler scheduler = new FakeScheduler();
    private final FakeHost host = new FakeHost();
    private final FakeListener listener = new FakeListener();

    private AgentSupervisor supervisor(AgentSupervisor.Policy policy) {
        return new AgentSupervisor(
            host,
            listener,
            policy,
            scheduler,
            clock
        );
    }

    private AgentSupervisor startRunning(AgentSupervisor supervisor) {
        supervisor.start();
        scheduler.runDelay(0L);
        assertNotNull(host.callbacks);
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        assertEquals(AgentSupervisor.STATE_RUNNING, supervisor.getState());
        return supervisor;
    }

    @Test
    public void startGuardRequiresProvisionedAndNotUnpaired() {
        assertFalse(AgentSupervisor.isStartAllowed(false, false));
        assertFalse(AgentSupervisor.isStartAllowed(false, true));
        assertFalse(AgentSupervisor.isStartAllowed(true, true));
        assertTrue(AgentSupervisor.isStartAllowed(true, false));
    }

    @Test
    public void manualStartIgnoresDoubleStartWhileActive() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        supervisor.start();
        scheduler.runDelay(0L);
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        assertEquals(1, host.starts);
        supervisor.start();
        assertEquals(1, host.starts);
        assertEquals(AgentSupervisor.STATE_RUNNING, supervisor.getState());
    }

    @Test
    public void crashBackoffIsBoundedAndSurfacesErrorAfterLimit() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        long[] expectedDelays = new long[] { 2_000L, 5_000L, 15_000L, 30_000L };
        for (int i = 0; i < expectedDelays.length; i++) {
            host.callbacks.onRuntimeEnded(
                host.lastGeneration,
                null,
                new RuntimeException("boom " + i)
            );
            assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
            assertEquals(expectedDelays[i], scheduler.lastDelay());
            assertEquals(i + 1, supervisor.getRestartCount());
            scheduler.runDelay(expectedDelays[i]);
            host.callbacks.onRuntimeRunning(host.lastGeneration);
            assertEquals(AgentSupervisor.STATE_RUNNING, supervisor.getState());
        }
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("boom final")
        );
        assertEquals(AgentSupervisor.STATE_ERROR, supervisor.getState());
        assertEquals(4, supervisor.getRestartCount());
        assertTrue(listener.errors.get(listener.errors.size() - 1).contains("limit"));
    }

    @Test
    public void crashLoopCooldownRetriesAndResetsBudget() {
        AgentSupervisor.Policy policy = new AgentSupervisor.Policy(
            1,
            60_000L,
            new long[] { 10L },
            1_000_000L,
            90_000L,
            5_000L,
            0L,
            600_000L
        );
        AgentSupervisor supervisor = supervisor(policy);
        startRunning(supervisor);
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("boom 1")
        );
        assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
        assertEquals(10L, scheduler.lastDelay());
        scheduler.runDelay(10L);
        host.callbacks.onRuntimeRunning(host.lastGeneration);

        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("boom 2")
        );
        assertEquals(AgentSupervisor.STATE_ERROR, supervisor.getState());
        assertEquals(600_000L, scheduler.lastDelay());
        assertTrue(
            listener.errors.get(listener.errors.size() - 1).contains(
                "cooldown"
            )
        );
        int startsBefore = host.starts;
        scheduler.runDelay(600_000L);
        assertEquals(startsBefore + 1, host.starts);
        assertEquals(AgentSupervisor.STATE_STARTING, supervisor.getState());
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        assertEquals(AgentSupervisor.STATE_RUNNING, supervisor.getState());
        assertTrue(listener.events.contains("agentRetryAfterCooldown"));

        // The cooldown reset the budget, so the next crash backs off instead
        // of immediately hitting the crash-loop limit again.
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("boom 3")
        );
        assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
        assertEquals(10L, scheduler.lastDelay());
    }

    @Test
    public void intentionalStopCancelsCrashLoopCooldown() {
        AgentSupervisor.Policy policy = new AgentSupervisor.Policy(
            1,
            60_000L,
            new long[] { 10L },
            1_000_000L,
            90_000L,
            5_000L,
            0L,
            600_000L
        );
        AgentSupervisor supervisor = supervisor(policy);
        startRunning(supervisor);
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("boom 1")
        );
        scheduler.runDelay(10L);
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("boom 2")
        );
        assertEquals(AgentSupervisor.STATE_ERROR, supervisor.getState());
        int startsBefore = host.starts;
        supervisor.stop();
        assertEquals(AgentSupervisor.STATE_STOPPED, supervisor.getState());
        scheduler.runDelay(600_000L);
        assertEquals(startsBefore, host.starts);
        assertEquals(AgentSupervisor.STATE_STOPPED, supervisor.getState());
    }

    @Test
    public void stableOnlinePeriodResetsCrashBackoff() {
        AgentSupervisor.Policy policy = new AgentSupervisor.Policy(
            4,
            60_000L,
            new long[] { 100L, 200L },
            1_000L,
            90_000L,
            5_000L,
            0L
        );
        AgentSupervisor supervisor = supervisor(policy);
        startRunning(supervisor);
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("first")
        );
        assertEquals(100L, scheduler.lastDelay());
        scheduler.runDelay(100L);
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        clock.now = 1_500L;
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("after stable period")
        );
        // Stable online period resets the consecutive backoff to 100 ms again.
        assertEquals(100L, scheduler.lastDelay());
    }

    @Test
    public void rollingWindowForgetsOldCrashes() {
        AgentSupervisor.Policy policy = new AgentSupervisor.Policy(
            2,
            1_000L,
            new long[] { 10L },
            10_000L,
            90_000L,
            5_000L,
            0L
        );
        AgentSupervisor supervisor = supervisor(policy);
        startRunning(supervisor);
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("crash 1")
        );
        scheduler.runDelay(10L);
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        clock.now = 1_500L;
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("crash after window")
        );
        assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
        scheduler.runDelay(10L);
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("crash 2")
        );
        assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
        scheduler.runDelay(10L);
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("crash 3")
        );
        assertEquals(AgentSupervisor.STATE_ERROR, supervisor.getState());
    }

    @Test
    public void restartClearsPreviousHeartbeatUntilFreshBackendConfirmation() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        host.callbacks.onStatusEvent(
            host.lastGeneration,
            "ONLINE",
            "2026-12-19T12:00:00Z",
            null
        );
        assertEquals(
            "2026-12-19T12:00:00Z",
            supervisor.getLastHeartbeat()
        );
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("boom")
        );
        scheduler.runDelay(2_000L);
        assertNull(supervisor.getLastHeartbeat());
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        assertNull(supervisor.getLastHeartbeat());
        host.callbacks.onStatusEvent(
            host.lastGeneration,
            "ONLINE",
            "2026-12-19T12:00:30Z",
            null
        );
        assertEquals(
            "2026-12-19T12:00:30Z",
            supervisor.getLastHeartbeat()
        );
    }

    @Test
    public void restartRequestedRestartsWithoutConsumingCrashBudget() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        for (int i = 0; i < 6; i++) {
            host.callbacks.onRuntimeEnded(
                host.lastGeneration,
                "restart_requested",
                null
            );
            assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
            assertEquals(250L, scheduler.lastDelay());
            scheduler.runDelay(250L);
            host.callbacks.onRuntimeRunning(host.lastGeneration);
        }
        assertEquals(7, host.starts);
        assertEquals(6, supervisor.getRestartCount());
        assertEquals(AgentSupervisor.STATE_RUNNING, supervisor.getState());
    }

    @Test
    public void unpairedStopsWithoutRestartAndNotifiesListener() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        int tasksBefore = scheduler.tasks.size();
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            "unpaired",
            null
        );
        assertEquals(AgentSupervisor.STATE_STOPPED, supervisor.getState());
        assertTrue(supervisor.isUnpaired());
        assertEquals(1, listener.unpairedCount);
        assertEquals(tasksBefore, scheduler.tasks.size());
        assertFalse(supervisor.isRunning());
    }

    @Test
    public void intentionalStopIgnoresStaleRuntimeCallbacks() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        int generation = host.lastGeneration;
        supervisor.stop();
        assertEquals(AgentSupervisor.STATE_STOPPED, supervisor.getState());
        assertEquals(1, host.stops);
        host.callbacks.onRuntimeEnded(
            generation,
            null,
            new RuntimeException("late crash")
        );
        assertEquals(AgentSupervisor.STATE_STOPPED, supervisor.getState());
        assertEquals(0, supervisor.getRestartCount());
    }

    @Test
    public void hungRuntimeIsForceStoppedAndRestarted() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        clock.now = 95_000L;
        scheduler.runDelay(5_000L);
        assertEquals(1, host.forceStops);
        assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
        assertEquals(2_000L, scheduler.lastDelay());
        assertEquals(1, supervisor.getRestartCount());
    }

    @Test
    public void statusEventsTrackHeartbeatAndBackendHealth() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        int beforeFirst = listener.statusChanges;
        host.callbacks.onStatusEvent(
            host.lastGeneration,
            "ONLINE",
            "2026-12-19T12:00:00Z",
            null
        );
        assertEquals(AgentSupervisor.STATE_RUNNING, supervisor.getState());
        assertEquals("2026-12-19T12:00:00Z", supervisor.getLastHeartbeat());
        assertNull(supervisor.getLastBackendError());
        assertTrue(listener.statusChanges > beforeFirst);

        int afterFirst = listener.statusChanges;
        host.callbacks.onStatusEvent(
            host.lastGeneration,
            "ONLINE",
            "2026-12-19T12:00:00Z",
            null
        );
        assertEquals(afterFirst, listener.statusChanges);
        host.callbacks.onStatusEvent(
            host.lastGeneration,
            "ONLINE",
            "2026-12-19T12:00:30Z",
            null
        );
        assertEquals("2026-12-19T12:00:30Z", supervisor.getLastHeartbeat());
        assertTrue(listener.statusChanges > afterFirst);

        host.callbacks.onStatusEvent(
            host.lastGeneration,
            "OFFLINE",
            null,
            "heartbeat_failed"
        );
        assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
        assertEquals("heartbeat_failed", supervisor.getLastBackendError());
        assertNull(supervisor.getLastRuntimeError());
    }

    @Test
    public void runtimeErrorsAreSeparateFromBackendErrors() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        host.callbacks.onStatusEvent(
            host.lastGeneration,
            "ONLINE",
            "2026-12-19T12:00:00Z",
            null
        );
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            null,
            new RuntimeException("local crash detail")
        );
        assertTrue(
            supervisor.getLastRuntimeError().contains("local crash detail")
        );
        assertNull(supervisor.getLastBackendError());
        assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());

        scheduler.runDelay(2_000L);
        host.callbacks.onRuntimeRunning(host.lastGeneration);
        assertEquals(AgentSupervisor.STATE_RUNNING, supervisor.getState());
        assertTrue(
            supervisor.getLastRuntimeError().contains("local crash detail")
        );

        host.callbacks.onStatusEvent(
            host.lastGeneration,
            "OFFLINE",
            null,
            "heartbeat_failed"
        );
        assertEquals("heartbeat_failed", supervisor.getLastBackendError());
        assertTrue(
            supervisor.getLastRuntimeError().contains("local crash detail")
        );
    }

    @Test
    public void hungRuntimeRecordsActionableRestartReason() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        clock.now = 95_000L;
        scheduler.runDelay(5_000L);
        assertEquals(1, host.forceStops);
        assertTrue(supervisor.getLastRuntimeError().contains("hung"));
        assertNull(supervisor.getLastBackendError());
    }

    @Test
    public void unsolicitedStoppedResultUsesCrashRecovery() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        host.callbacks.onRuntimeEnded(
            host.lastGeneration,
            "stopped",
            null
        );
        assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
        assertEquals(1, supervisor.getRestartCount());
        assertEquals(2_000L, scheduler.lastDelay());
        assertTrue(
            listener.errors.get(listener.errors.size() - 1).contains(
                "unexpectedly"
            )
        );
    }

    @Test
    public void runtimeAliveEventResetsHangTimer() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        clock.now = 95_000L;
        host.callbacks.onRuntimeAlive(host.lastGeneration);
        clock.now = 130_000L;
        scheduler.runDelay(5_000L);
        assertEquals(0, host.forceStops);
        assertEquals(AgentSupervisor.STATE_RUNNING, supervisor.getState());
        clock.now = 230_000L;
        scheduler.runDelay(5_000L);
        assertEquals(1, host.forceStops);
        assertEquals(AgentSupervisor.STATE_RECONNECTING, supervisor.getState());
    }

    @Test
    public void stopAndWaitWaitsForHostShutdownGrace() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        assertTrue(supervisor.stopAndWait(35_000L));
        assertEquals(AgentSupervisor.STATE_STOPPED, supervisor.getState());
        assertEquals(1, host.stops);
        assertEquals(1, host.awaitStops);
        assertEquals(35_000L, host.lastAwaitTimeoutMs);

        host.awaitStoppedResult = false;
        assertFalse(supervisor.stopAndWait(1_000L));
        assertEquals(2, host.awaitStops);
    }

    @Test
    public void wakeDelegatesToRuntimeHost() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        supervisor.wake();
        assertEquals(1, host.wakes);
    }

    @Test
    public void clearUnpairedAllowsFreshStart() {
        AgentSupervisor supervisor = supervisor(AgentSupervisor.Policy.defaults());
        startRunning(supervisor);
        host.callbacks.onRuntimeEnded(host.lastGeneration, "unpaired", null);
        assertTrue(supervisor.isUnpaired());
        supervisor.clearUnpaired();
        assertFalse(supervisor.isUnpaired());
        supervisor.start();
        scheduler.runDelay(0L);
        assertEquals(2, host.starts);
        assertEquals(AgentSupervisor.STATE_STARTING, supervisor.getState());
    }
}
