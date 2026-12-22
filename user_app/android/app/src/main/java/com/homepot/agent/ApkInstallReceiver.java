package com.homepot.agent;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;
import android.util.Log;

/** Receives PackageInstaller session results and reports terminal outcomes. */
public class ApkInstallReceiver extends BroadcastReceiver {

    static final String ACTION_INSTALL_RESULT =
        "com.homepot.agent.action.INSTALL_RESULT";
    static final String EXTRA_COMMAND_ID = "command_id";
    static final String EXTRA_VERSION = "version";
    static final String EXTRA_ROLLBACK = "rollback";
    static final String EXTRA_SESSION_ID = "session_id";
    private static final String TAG = "HomepotApkInstall";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) return;
        int status = intent.getIntExtra(
            PackageInstaller.EXTRA_STATUS,
            PackageInstaller.STATUS_FAILURE
        );
        String commandId = intent.getStringExtra(EXTRA_COMMAND_ID);
        String version = intent.getStringExtra(EXTRA_VERSION);
        boolean rollback = intent.getBooleanExtra(EXTRA_ROLLBACK, false);
        int sessionId = intent.getIntExtra(EXTRA_SESSION_ID, -1);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            AppEventLog.info(
                context,
                "app_update",
                "Install confirmation requested for version " +
                (version == null ? "unknown" : version)
            );
            AgentRuntimeManager.get(context).dispatchAppUpdateStatus(
                "awaiting_confirmation",
                version,
                "Confirm installation of version " + version
            );
            Intent confirm = parcelableIntent(intent);
            if (confirm == null) {
                failConfirmation(
                    context,
                    commandId,
                    version,
                    sessionId,
                    "Install confirmation intent is missing"
                );
                return;
            }
            confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            // Start the system prompt directly only when this app is already
            // visible. Background launches are blocked on Android 10+, so
            // surface a notification with the same confirmation PendingIntent.
            // The activity lives in the main process, so foreground state is
            // forwarded to the :agent process through the control provider.
            boolean foreground = AgentRuntimeManager
                .get(context)
                .isAppForeground();
            if (foreground && tryStart(context, confirm)) {
                return;
            }
            if (
                AgentNotifications.showInstallConfirmationNotification(
                    context,
                    confirm,
                    version
                )
            ) {
                return;
            }
            if (
                !foreground &&
                Build.VERSION.SDK_INT < Build.VERSION_CODES.Q &&
                tryStart(context, confirm)
            ) {
                return;
            }
            failConfirmation(
                context,
                commandId,
                version,
                sessionId,
                "Unable to show the install confirmation; enable notifications " +
                "or open HOMEPOT Agent and retry"
            );
            return;
        }
        AgentNotifications.cancelInstallConfirmationNotification(context);
        AgentRuntimeManager.get(context).onApkInstallFinished(sessionId);
        String statusMessage = intent.getStringExtra(
            PackageInstaller.EXTRA_STATUS_MESSAGE
        );
        if (status == PackageInstaller.STATUS_SUCCESS) {
            String label = rollback ? "Rollback installed" : "Update installed";
            AppEventLog.info(
                context,
                "app_update",
                version == null ? label : label + " " + version
            );
            ApkUpdateManager.reportResult(
                context,
                commandId,
                "completed",
                version == null ? label : label + " " + version,
                version
            );
            AgentRuntimeManager.get(context).dispatchAppUpdateStatus(
                "installed",
                version,
                label
            );
            return;
        }
        String detail = (
            statusMessage == null || statusMessage.trim().isEmpty()
                ? "Install failed (status " + status + ")"
                : statusMessage.trim()
        );
        AppEventLog.error(
            context,
            "app_update",
            "Install failed: " + detail
        );
        ApkUpdateManager.reportResult(
            context,
            commandId,
            "failed",
            detail,
            version
        );
        AgentRuntimeManager.get(context).dispatchAppUpdateStatus(
            "error",
            version,
            detail
        );
    }

    private static void failConfirmation(
        Context context,
        String commandId,
        String version,
        int sessionId,
        String detail
    ) {
        AppEventLog.error(
            context,
            "app_update",
            "Install confirmation failed: " + detail
        );
        ApkUpdateManager.abandonSession(context, sessionId);
        AgentRuntimeManager.get(context).onApkInstallFinished(sessionId);
        ApkUpdateManager.reportResult(
            context,
            commandId,
            "failed",
            detail,
            version
        );
        AgentRuntimeManager.get(context).dispatchAppUpdateStatus(
            "error",
            version,
            detail
        );
    }

    private static boolean tryStart(Context context, Intent confirm) {
        try {
            context.startActivity(confirm);
            return true;
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Unable to open install confirmation: " + error.getMessage()
            );
            return false;
        }
    }

    private static Intent parcelableIntent(Intent intent) {
        if (Build.VERSION.SDK_INT >= 33) {
            return intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent.class);
        }
        @SuppressWarnings("deprecation")
        Intent value = intent.getParcelableExtra(Intent.EXTRA_INTENT);
        return value;
    }
}
