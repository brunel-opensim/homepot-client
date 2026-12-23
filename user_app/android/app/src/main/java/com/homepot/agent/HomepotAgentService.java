package com.homepot.agent;

import android.annotation.SuppressLint;
import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.Log;
import androidx.core.app.NotificationCompat;
import androidx.core.content.ContextCompat;

/**
 * Foreground service that owns the embedded Python agent runtime lifetime.
 *
 * <p>The service is non-exported and uses the {@code specialUse} foreground
 * service type for an enterprise device-management agent. It starts only when
 * the device is provisioned and not unpaired; remote unpair and intentional
 * stop never auto-restart the runtime.
 */
public class HomepotAgentService extends Service implements AgentRuntimeManager.Listener {

    static final String ACTION_START = "com.homepot.agent.action.START_AGENT";
    static final String ACTION_STOP = "com.homepot.agent.action.STOP_AGENT";
    static final int NOTIFICATION_ID = 4101;
    private static final String TAG = "HomepotAgentService";

    private static volatile boolean serviceRunning = false;

    private AgentRuntimeManager manager;
    private boolean foregroundStarted = false;
    private volatile boolean stopping = false;

    static void start(Context context) {
        Context appContext = context.getApplicationContext();
        Intent intent = new Intent(appContext, HomepotAgentService.class);
        intent.setAction(ACTION_START);
        ContextCompat.startForegroundService(appContext, intent);
        AgentPushTokens.requestTokenAsync(appContext);
    }

    static void stop(Context context) {
        Context appContext = context.getApplicationContext();
        if (!isServiceRunning(appContext)) {
            return;
        }
        Intent intent = new Intent(appContext, HomepotAgentService.class);
        intent.setAction(ACTION_STOP);
        try {
            // Keep the foreground service alive long enough for the Python
            // agent to post its final OFFLINE heartbeat before tearing down.
            ContextCompat.startForegroundService(appContext, intent);
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Unable to request graceful stop; stopping service directly: " +
                error.getMessage()
            );
            appContext.stopService(
                new Intent(appContext, HomepotAgentService.class)
            );
        }
    }

    static boolean isServiceRunning() {
        return serviceRunning;
    }

    /** Cross-process query used by the plugin/tests in the main process. */
    static boolean isServiceRunning(Context context) {
        return AgentRuntimeManager.get(context).isServiceRunning();
    }

    @Override
    public void onCreate() {
        super.onCreate();
        serviceRunning = true;
        manager = AgentRuntimeManager.get(this);
        AgentNotifications.ensureChannels(this);
        manager.addListener(this);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? null : intent.getAction();
        if (ACTION_STOP.equals(action)) {
            AppEventLog.info(this, "service", "Agent stop requested");
            manager.setAgentEnabledBestEffort(false);
            if (!foregroundStarted) {
                startForegroundWithStatus(manager.getStatus());
            }
            manager.stop();
            beginGracefulStop();
            return START_NOT_STICKY;
        }
        stopping = false;
        boolean started;
        try {
            started = manager.start();
        } catch (RuntimeException error) {
            Log.w(TAG, "Unable to start embedded agent: " + error.getMessage());
            AppEventLog.error(
                this,
                "service",
                "Unable to start embedded agent: " + error.getMessage()
            );
            started = false;
        }
        if (!started) {
            // The service may have been launched with startForegroundService;
            // enter foreground briefly before stopping so Android's 5-second
            // contract is always satisfied even when credentials were cleared.
            AppEventLog.warning(
                this,
                "service",
                "Agent service could not start; credentials missing or unpaired"
            );
            startForegroundWithStatus(manager.getStatus());
            stopForeground(STOP_FOREGROUND_REMOVE);
            foregroundStarted = false;
            stopSelf(startId);
            return START_NOT_STICKY;
        }
        AppEventLog.info(this, "service", "Agent service started");
        startForegroundWithStatus(manager.getStatus());
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        stopping = false;
        if (manager != null) {
            manager.removeListener(this);
            manager.stop();
        }
        if (foregroundStarted) {
            stopForeground(STOP_FOREGROUND_REMOVE);
            foregroundStarted = false;
        }
        serviceRunning = false;
        AppEventLog.info(this, "service", "Agent service stopped");
        super.onDestroy();
    }

    private void beginGracefulStop() {
        synchronized (this) {
            if (stopping) {
                return;
            }
            stopping = true;
        }
        final AgentRuntimeManager activeManager = manager;
        final long waitMs = activeManager != null
            ? activeManager.shutdownWaitTimeoutMs()
            : 35_000L;
        Thread waiter = new Thread(
            () -> {
                boolean stopped =
                    activeManager == null ||
                    activeManager.awaitRuntimeStopped(waitMs);
                if (!stopped && activeManager != null) {
                    AppEventLog.warning(
                        this,
                        "service",
                        "Agent runtime did not stop within " +
                        waitMs +
                        "ms; forcing stop"
                    );
                    activeManager.forceStopRuntime();
                }
                new Handler(Looper.getMainLooper()).post(() -> {
                    synchronized (HomepotAgentService.this) {
                        if (!stopping) {
                            return;
                        }
                        stopping = false;
                    }
                    if (foregroundStarted) {
                        stopForeground(STOP_FOREGROUND_REMOVE);
                        foregroundStarted = false;
                    }
                    stopSelf();
                });
            },
            "homepot-agent-graceful-stop"
        );
        waiter.setDaemon(true);
        waiter.start();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onStatusChanged(AgentStatus status) {
        if (AgentSupervisor.STATE_STOPPED.equals(status.state)) {
            if (foregroundStarted) {
                updateNotification(status);
            }
            beginGracefulStop();
            return;
        }
        if (foregroundStarted) {
            updateNotification(status);
        }
    }

    @Override
    public void onEvent(String event, String payloadJson) {
        // Event listeners are forwarded to the Capacitor plugin by the manager.
    }

    @Override
    public void onUnpaired() {
        AppEventLog.info(
            this,
            "unpair",
            "Agent service stopped after remote unpair"
        );
        beginGracefulStop();
    }

    private void startForegroundWithStatus(AgentStatus status) {
        Notification notification = buildRuntimeNotification(status);
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            );
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
        foregroundStarted = true;
    }

    @SuppressLint("MissingPermission")
    private void updateNotification(AgentStatus status) {
        if (!AgentNotifications.canPostNotifications(this)) {
            return;
        }
        NotificationManager notificationManager = getSystemService(
            NotificationManager.class
        );
        if (notificationManager == null) {
            return;
        }
        notificationManager.notify(
            NOTIFICATION_ID,
            buildRuntimeNotification(status)
        );
    }

    private Notification buildRuntimeNotification(AgentStatus status) {
        Intent launch = new Intent(this, MainActivity.class);
        launch.setFlags(
            Intent.FLAG_ACTIVITY_SINGLE_TOP |
            Intent.FLAG_ACTIVITY_CLEAR_TOP
        );
        PendingIntent contentIntent = PendingIntent.getActivity(
            this,
            0,
            launch,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        return new NotificationCompat.Builder(
            this,
            AgentNotifications.RUNTIME_CHANNEL_ID
        )
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("HOMEPOT Agent")
            .setContentText(stateLabel(status))
            .setContentIntent(contentIntent)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setShowWhen(false)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .build();
    }

    private static String stateLabel(AgentStatus status) {
        if (AgentStatus.LOCAL_HEALTH_RESTARTING.equals(status.localHealth)) {
            return "Restarting";
        }
        if (AgentStatus.LOCAL_HEALTH_ERROR.equals(status.localHealth)) {
            return "Error";
        }
        if (AgentStatus.LOCAL_HEALTH_STARTING.equals(status.localHealth)) {
            return "Starting";
        }
        if (AgentStatus.LOCAL_HEALTH_HEALTHY.equals(status.localHealth)) {
            if (
                AgentStatus.BACKEND_UNREACHABLE.equals(
                    status.backendReachability
                )
            ) {
                return "Running - backend unreachable";
            }
            return "Running";
        }
        if (AgentStatus.LOCAL_HEALTH_STOPPED.equals(status.localHealth)) {
            return "Stopped";
        }
        return "Stopped";
    }
}
